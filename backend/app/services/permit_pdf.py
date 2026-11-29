"""Local PDF inspection and permit data scraping. No network calls."""
from datetime import date
from decimal import Decimal, InvalidOperation
from io import BytesIO
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unicodedata

from pypdf import PdfReader

try:
    import pymupdf  # type: ignore
except ImportError:
    pymupdf = None

MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_PAGES = 50
MAX_TEXT = 1_000_000
FIELDS = ("holder", "permit_number", "water_body", "valid_from", "valid_until", "monthly_demands")

PT_MONTHS = {
    "janeiro": 1,
    "fevereiro": 2,
    "marco": 3,
    "março": 3,
    "abril": 4,
    "maio": 5,
    "junho": 6,
    "julho": 7,
    "agosto": 8,
    "setembro": 9,
    "outubro": 10,
    "novembro": 11,
    "dezembro": 12,
}

MONTH_NAMES_PT = (
    "Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho",
    "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro",
)


def _fold(value: str) -> str:
    normalized = unicodedata.normalize("NFD", value or "")
    return "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn").casefold()


def _parse_br_decimal(raw: str | None) -> Decimal | None:
    if not raw:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if "," in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def _format_decimal(value: Decimal | None) -> str | None:
    if value is None:
        return None
    normalized = value.normalize()
    text = format(normalized, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _add_years(start: date, years: int) -> date:
    try:
        return start.replace(year=start.year + years)
    except ValueError:
        # Handle Feb 29 -> Feb 28 on non-leap target years
        return start.replace(year=start.year + years, day=28)


def parse_portuguese_date(text: str) -> date | None:
    if not text:
        return None
    match = re.search(
        r"(\d{1,2})\s+de\s+([A-Za-zÀ-ÿçÇ]+)\s+de\s+(\d{4})",
        text,
        flags=re.IGNORECASE,
    )
    if match:
        day_num = int(match.group(1))
        month_key = _fold(match.group(2))
        year_num = int(match.group(3))
        month_num = PT_MONTHS.get(month_key)
        if month_num:
            try:
                return date(year_num, month_num, day_num)
            except ValueError:
                return None
    slash_match = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", text)
    if slash_match:
        try:
            return date(int(slash_match.group(3)), int(slash_match.group(2)), int(slash_match.group(1)))
        except ValueError:
            return None
    return None


def parse_validity_years(text: str) -> int | None:
    if not text:
        return None
    match = re.search(r"(\d+)\s*ano", text, flags=re.IGNORECASE)
    if match:
        years = int(match.group(1))
        return years if years > 0 else None
    return None


def _extract_pages_pymupdf(payload: bytes) -> list[str] | None:
    if pymupdf is None:
        return None
    try:
        doc = pymupdf.open(stream=payload, filetype="pdf")
        try:
            return [doc[i].get_text() or "" for i in range(len(doc))]
        finally:
            doc.close()
    except Exception:
        return None


def _extract_by_main_py_indices(linhas: list[str], linhas2: list[str]) -> dict:
    """Exact index algorithm from pdf-scraping/main.py when line counts match."""
    result: dict = {}
    try:
        if len(linhas) >= 19 and ":" in linhas[13] and ":" in linhas[14] and ":" in linhas[16] and ":" in linhas[17] and ":" in linhas[18]:
            lancamento_raw = linhas[0]
            if "º" in linhas[1]:
                portaria_part = linhas[1].split("º", 1)[1].strip()
                result["permit_number"] = portaria_part.split(",", 1)[0].strip()
                if not parse_portuguese_date(lancamento_raw):
                    lancamento_raw = linhas[1]
            elif "de" in linhas[0].lower():
                lancamento_raw = linhas[0]
            result["lancamento_raw"] = lancamento_raw
            result["interference_code"] = linhas[13].split(":", 1)[1].strip()
            result["water_body"] = linhas[14].split(":", 1)[1].strip()
            municipio_uf = linhas[16].split(":", 1)[1].strip()
            if "/" in municipio_uf:
                mun_part, uf_part = municipio_uf.split("/", 1)
                result["municipality"] = mun_part.strip()
                result["state"] = uf_part.strip()[:2].upper()
            else:
                result["municipality"] = municipio_uf
            result["coordinates_gms"] = linhas[17].split(":", 1)[1].strip()
            result["validity_raw"] = linhas[18].split(":", 1)[1].strip()

        if len(linhas2) >= 86:
            area_val = _parse_br_decimal(linhas2[18])
            if area_val is not None:
                result["irrigated_area_ha"] = _format_decimal(area_val)
            inicio = 26
            matrix = []
            for i in range(12):
                idx = inicio + (i * 5)
                mes = linhas2[idx].strip()
                vazao_m3_h = linhas2[idx + 1].strip()
                horas_dia = linhas2[idx + 2].strip()
                dias_mes = linhas2[idx + 3].strip()
                vol_max = linhas2[idx + 4].strip()
                if _fold(mes) not in PT_MONTHS:
                    matrix = []
                    break
                matrix.append([mes, vazao_m3_h, horas_dia, dias_mes, vol_max])
            if len(matrix) == 12:
                result["matrix"] = matrix
    except Exception:
        pass
    return result


def _find_label_value(lines: list[str], label_pattern: str) -> str | None:
    regex = re.compile(label_pattern, flags=re.IGNORECASE)
    for idx, line in enumerate(lines):
        match = regex.search(line)
        if not match:
            continue
        after = line[match.end():].strip()
        if after:
            return after
        for next_idx in range(idx + 1, min(idx + 4, len(lines))):
            candidate = lines[next_idx].strip()
            if candidate:
                return candidate
    return None


def scrape_outorga_pdf(payload: bytes, pages_text: list[str]) -> dict:
    """Extract permit metadata and the [12][5] monthly demand matrix from an outorga PDF."""
    mupdf_pages = _extract_pages_pymupdf(payload)
    active_pages = mupdf_pages if mupdf_pages and len(mupdf_pages) >= 1 else pages_text
    page1_text = active_pages[0] if active_pages else ""
    page2_text = active_pages[1] if len(active_pages) > 1 else ""
    full_text = "\n".join(active_pages)

    linhas = [line.strip() for line in page1_text.splitlines() if line.strip()]
    linhas2 = [line.strip() for line in page2_text.splitlines() if line.strip()]
    all_lines = [line.strip() for line in full_text.splitlines() if line.strip()]

    scraped = _extract_by_main_py_indices(linhas, linhas2)

    # Header: OUTORGA nº 1675, DE 3 DE NOVEMBRO DE 2026
    header_text = " ".join(all_lines[:6])
    if not scraped.get("permit_number"):
        m_permit = re.search(r"OUTORGA\s+n[º°o.]*\s*([0-9A-Za-z./-]+)", header_text, flags=re.IGNORECASE)
        if m_permit:
            scraped["permit_number"] = m_permit.group(1).strip().rstrip(",")

    issued_date = parse_portuguese_date(scraped.get("lancamento_raw") or "") or parse_portuguese_date(header_text)
    if issued_date:
        scraped["issued_on"] = issued_date.isoformat()
        scraped["valid_from"] = issued_date.isoformat()

    if not scraped.get("holder"):
        holder = _find_label_value(all_lines, r"Usu[áa]rio\s+de\s+Recursos\s+H[íi]dricos\s*:")
        if holder:
            scraped["holder"] = holder

    if not scraped.get("interference_code"):
        code = _find_label_value(all_lines, r"C[óo]digo\s+da\s+interfer[êe]ncia\s*:")
        if code:
            scraped["interference_code"] = code

    if not scraped.get("water_body"):
        wb = _find_label_value(all_lines, r"(?:Nome\s+do\s+)?Corpo\s+h[íi]drico\s*:")
        if wb:
            scraped["water_body"] = wb

    if not scraped.get("municipality") or not scraped.get("state"):
        mun_uf = _find_label_value(all_lines, r"Munic[íi]pio\s*/\s*UF\s*:")
        if mun_uf:
            if "/" in mun_uf:
                mun_part, uf_part = mun_uf.rsplit("/", 1)
                scraped["municipality"] = mun_part.strip()
                scraped["state"] = uf_part.strip()[:2].upper()
            else:
                scraped["municipality"] = mun_uf.strip()

    if not scraped.get("coordinates_gms"):
        coords = _find_label_value(all_lines, r"Coordenadas\s+geogr[áa]ficas\s*:")
        if coords:
            scraped["coordinates_gms"] = coords

    if not scraped.get("validity_raw"):
        validity_raw = _find_label_value(all_lines, r"Vig[êe]ncia\s*:")
        if validity_raw:
            scraped["validity_raw"] = validity_raw

    validity_years = parse_validity_years(scraped.get("validity_raw") or "")
    if validity_years is not None:
        scraped["validity_years"] = validity_years
        if issued_date:
            scraped["valid_until"] = _add_years(issued_date, validity_years).isoformat()

    if not scraped.get("irrigated_area_ha"):
        area_raw = _find_label_value(all_lines, r"[ÁA]rea\s+irrigada\s+total\s*\(ha\)\s*:")
        area_dec = _parse_br_decimal(area_raw)
        if area_dec is not None:
            scraped["irrigated_area_ha"] = _format_decimal(area_dec)

    # Extract [12][5] matrix if not already extracted via index slicing
    matrix: list[list[str]] = scraped.get("matrix") or []
    if len(matrix) != 12:
        matrix = []
        search_lines = linhas2 if linhas2 else all_lines
        for month_idx, month_label in enumerate(MONTH_NAMES_PT, start=1):
            month_fold = _fold(month_label)
            found_row = None
            for line_i, line in enumerate(search_lines):
                tokens = line.split()
                if not tokens:
                    continue
                first_fold = _fold(tokens[0])
                if first_fold == month_fold:
                    if len(tokens) >= 5:
                        found_row = [month_label, tokens[1], tokens[2], tokens[3], tokens[4]]
                        break
                    elif len(tokens) == 1 and line_i + 4 < len(search_lines):
                        found_row = [
                            month_label,
                            search_lines[line_i + 1].strip(),
                            search_lines[line_i + 2].strip(),
                            search_lines[line_i + 3].strip(),
                            search_lines[line_i + 4].strip(),
                        ]
                        break
            if found_row:
                matrix.append(found_row)
        if len(matrix) == 12:
            scraped["matrix"] = matrix

    demands = []
    if len(matrix) == 12:
        for i, row in enumerate(matrix, start=1):
            mes_name, vazao_raw, horas_raw, dias_raw, vol_raw = row
            vazao_dec = _parse_br_decimal(vazao_raw)
            horas_dec = _parse_br_decimal(horas_raw)
            dias_dec = _parse_br_decimal(dias_raw)
            vol_dec = _parse_br_decimal(vol_raw)
            if None in (vazao_dec, horas_dec, dias_dec, vol_dec):
                demands = []
                break
            demands.append({
                "month": i,
                "month_name": mes_name,
                "max_flow_m3_h": _format_decimal(vazao_dec),
                "daily_hours": _format_decimal(horas_dec),
                "authorized_days": int(dias_dec),
                "monthly_volume_m3": _format_decimal(vol_dec),
            })
    if len(demands) == 12:
        scraped["demands"] = demands

    if scraped.get("permit_number") and scraped.get("water_body"):
        scraped["suggested_name"] = f"Outorga Nº {scraped['permit_number']} - {scraped['water_body']}"
    elif scraped.get("permit_number"):
        scraped["suggested_name"] = f"Outorga Nº {scraped['permit_number']}"

    return scraped


def _page_has_image(page) -> bool:
    try:
        resources = page.get("/Resources") or {}
        xobjects = resources.get("/XObject") or {}
        for reference in xobjects.values():
            obj = reference.get_object()
            if obj.get("/Subtype") == "/Image":
                return True
    except Exception:
        return False
    return False


def _resolve_binary(value: str | None) -> str | None:
    if not value or not value.strip():
        return None
    candidate = Path(value.strip())
    if candidate.is_file():
        return str(candidate.resolve())
    return shutil.which(value.strip())


def _run_local_ocr(payload: bytes, pages, tesseract, renderer, languages, timeout_seconds):
    fragments = []
    with tempfile.TemporaryDirectory(prefix="triton-local-ocr-") as work:
        root = Path(work)
        pdf_path = root / "source.pdf"
        pdf_path.write_bytes(payload)
        for page_number in pages:
            prefix = root / f"page-{page_number}"
            subprocess.run(
                [renderer, "-f", str(page_number), "-l", str(page_number), "-singlefile", "-r", "200", "-png", str(pdf_path), str(prefix)],
                check=True, capture_output=True, timeout=timeout_seconds,
            )
            image_path = prefix.with_suffix(".png")
            extracted = subprocess.run(
                [tesseract, str(image_path), "stdout", "-l", languages],
                check=True, capture_output=True, timeout=timeout_seconds,
            )
            fragments.append(extracted.stdout.decode("utf-8", errors="replace"))
    return "\n".join(fragments)


def inspect_pdf(payload: bytes, content_type: str | None, *, ocr_config=None) -> tuple[str, str, dict]:
    normalized_ct = (content_type or "").split(";", 1)[0].strip().casefold()
    if normalized_ct not in {"application/pdf", "application/x-pdf", "application/octet-stream", ""} or not payload.startswith(b"%PDF-") or len(payload) > MAX_PDF_BYTES:
        raise ValueError("Envie um PDF válido de até 10 MiB")
    try:
        reader = PdfReader(BytesIO(payload), strict=True)
        if reader.is_encrypted:
            raise ValueError("PDF protegido por senha não é aceito")
        if not 1 <= len(reader.pages) <= MAX_PAGES:
            raise ValueError("O PDF deve conter entre 1 e 50 páginas")
        fragments = []
        image_pages = []
        total = 0
        for page_number, page in enumerate(reader.pages, start=1):
            text = page.extract_text() or ""
            total += len(text)
            if total > MAX_TEXT:
                raise ValueError("Texto extraído excede o limite permitido")
            fragments.append(text)
            if not text.strip() and _page_has_image(page):
                image_pages.append(page_number)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("PDF inválido ou não suportado") from exc
    text = "\n".join(fragments)
    status = "pending_review" if text.strip() else ("ocr_unavailable" if image_pages else "no_text_found")
    if image_pages:
        enabled = bool(getattr(ocr_config, "ocr_enabled", False))
        tesseract = _resolve_binary(getattr(ocr_config, "ocr_tesseract_command", "")) if ocr_config else None
        renderer = _resolve_binary(getattr(ocr_config, "ocr_pdf_renderer_command", "")) if ocr_config else None
        if enabled and tesseract and renderer:
            try:
                scanned_text = _run_local_ocr(
                    payload, image_pages, tesseract, renderer,
                    getattr(ocr_config, "ocr_languages", "por+eng"),
                    getattr(ocr_config, "ocr_timeout_seconds", 30),
                )
                text = (text + "\n" + scanned_text).strip()
                status = "pending_review" if text else "ocr_empty"
            except (OSError, subprocess.SubprocessError):
                status = "ocr_failed"
        else:
            status = "ocr_unavailable"
    elif text.strip():
        status = "pending_review"
    fields = {field: {"status": "não localizado", "value": None} for field in FIELDS}
    if text.strip():
        scraped = scrape_outorga_pdf(payload, fragments)
        if scraped:
            for key in ("holder", "permit_number", "water_body", "valid_from", "valid_until"):
                val = scraped.get(key)
                if val:
                    fields[key] = {"status": "extraído", "value": val}
            if scraped.get("demands"):
                fields["monthly_demands"] = {"status": "extraído", "value": scraped["demands"]}
            fields["scraped"] = scraped
    return status, text, fields
