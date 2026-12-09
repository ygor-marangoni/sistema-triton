"""Extrator puro de tarifas da CEMIG (web scraping da tabela B2 Rural e catálogo ANEEL).

Responsabilidade única: buscar o HTML/JSON da fonte oficial e devolver um
dicionário estruturado (serializável em JSON) pronto para consumo pelos
serviços de cálculo de energia e pelas rotas da API, sem acesso a banco de
dados ou estado da aplicação.
"""
from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
import re
import unicodedata
from zoneinfo import ZoneInfo

import httpx


RESOURCE_ID = "fcf2906c-7c32-4b9b-a637-054e7a5234f4"
API_URL = "https://dadosabertos.aneel.gov.br/api/3/action/datastore_search"
CEMIG_TARIFFS_URL = "https://www.cemig.com.br/valores-e-tarifas/tarifas-vigentes/"
SOURCE_URL = f"https://dadosabertos.aneel.gov.br/dataset/tarifas-distribuidoras-energia-eletrica/resource/{RESOURCE_ID}"
PAGE_SIZE = 1000
MAX_ROWS = 20000
MAX_RESPONSE_BYTES = 10 * 1024 * 1024
MAX_RATE_PER_KWH = Decimal("10")
FLAG_KEYS = (("vermelha 2", "vermelha_2"), ("vermelha 1", "vermelha_1"), ("amarela", "amarela"), ("verde", "verde"))


class AneelTariffError(ValueError):
    """Erro de coleta ou estrutura incompatível na fonte tarifária."""


class _HtmlTableParser(HTMLParser):
    """Extrai todas as tabelas (`<table>`, `<tr>`, `<td>`/`<th>`) do HTML."""

    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._in_table = False
        self._in_row = False
        self._in_cell = False
        self._current_table: list[list[str]] = []
        self._current_row: list[str] = []
        self._current_cell: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        tag_lower = tag.lower()
        if tag_lower == "table":
            self._in_table = True
            self._current_table = []
        elif tag_lower == "tr" and self._in_table:
            self._in_row = True
            self._current_row = []
        elif tag_lower in ("td", "th") and self._in_row:
            self._in_cell = True
            self._current_cell = []

    def handle_endtag(self, tag: str) -> None:
        tag_lower = tag.lower()
        if tag_lower in ("td", "th") and self._in_cell:
            self._in_cell = False
            text = "".join(self._current_cell).replace("\u200b", "").strip()
            self._current_row.append(text)
        elif tag_lower == "tr" and self._in_row:
            self._in_row = False
            if any(self._current_row):
                self._current_table.append(self._current_row)
        elif tag_lower == "table" and self._in_table:
            self._in_table = False
            if self._current_table:
                self.tables.append(self._current_table)

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._current_cell.append(data)


def _normalized(value) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    return "".join(char for char in text if not unicodedata.combining(char)).casefold().strip()


def tariff_flag_key(modality: str | None) -> str | None:
    """Mapeia a modalidade (ex.: 'Convencional - Bandeira verde') para sua chave padronizada."""
    normalized = _normalized(modality)
    return next((key for token, key in FLAG_KEYS if token in normalized), None)


def _decimal(value) -> Decimal:
    if value is None or str(value).strip() == "":
        raise AneelTariffError("A fonte não informa os dois componentes tarifários.")
    try:
        result = Decimal(str(value).strip().replace(",", "."))
    except InvalidOperation as exc:
        raise AneelTariffError("A fonte retornou um valor tarifário inválido.") from exc
    if not result.is_finite() or result < 0:
        raise AneelTariffError("A fonte retornou um valor tarifário inválido.")
    return result


def _date(value, *, required: bool) -> date | None:
    raw = str(value or "").strip()
    if not raw or _normalized(raw) in {"null", "none", "nao informado"}:
        if required:
            raise AneelTariffError("A fonte não informa o início de vigência.")
        return None
    for pattern in ("%Y-%m-%d", "%d/%m/%Y", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(raw[:19], pattern).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).date()
    except ValueError as exc:
        raise AneelTariffError("A fonte retornou uma data de vigência inválida.") from exc


def _rate_per_kwh(row: dict) -> Decimal:
    tusd = _decimal(row.get("VlrTUSD"))
    te = _decimal(row.get("VlrTE"))
    unit = _normalized(row.get("DscUnidadeTerciaria")).replace(" ", "")
    if unit in {"r$/mwh", "r$/mw.h", "r$/megawatt-hora"}:
        return (tusd + te) / Decimal(1000)
    if unit in {"r$/kwh", "r$/kw.h", "r$/kilowatt-hora"}:
        return tusd + te
    raise AneelTariffError("Unidade de tarifa da ANEEL não reconhecida; nenhum valor foi convertido.")


def parse_cemig_application_rows(records: list[dict], *, fetched_at: datetime | None = None) -> list[dict]:
    """Filtra e estrutura tarifas convencionais de baixa tensão da CEMIG vindas da ANEEL."""
    fetched_at = fetched_at or datetime.now(timezone.utc)
    if fetched_at.tzinfo is None or fetched_at.utcoffset() is None:
        raise ValueError("fetched_at precisa conter fuso horário")
    rows = []
    seen_ids = set()
    for row in records:
        if not isinstance(row, dict):
            continue
        row_id = row.get("_id")
        agent = _normalized(row.get("SigAgente"))
        tariff_base = _normalized(row.get("DscBaseTarifaria"))
        group = str(row.get("DscSubGrupo") or "").strip()
        modality = str(row.get("DscModalidadeTarifaria") or "").strip()
        post = _normalized(row.get("NomPostoTarifario"))
        unit = str(row.get("DscUnidadeTerciaria") or "").strip()

        if not str(row_id or "").isdigit():
            continue
        if "cemig" not in agent or "aplica" not in tariff_base:
            continue
        if not re.match(r"^B\d", group, flags=re.IGNORECASE):
            continue
        if _normalized(modality) != "convencional":
            continue
        if post and post not in {"nao se aplica", "unico", "convencional"}:
            continue
        if row_id in seen_ids:
            continue

        value = _rate_per_kwh(row)
        if value <= 0:
            continue
        start = _date(row.get("DatInicioVigencia"), required=True)
        end = _date(row.get("DatFimVigencia"), required=False)
        if end and end < start:
            continue

        class_parts = [group, row.get("DscClasse"), row.get("DscSubClasse"), row.get("DscDetalhe")]
        tariff_class = " · ".join(str(part).strip() for part in class_parts if str(part or "").strip())
        row_details = {
            key: row.get(key)
            for key in (
                "_id", "SigAgente", "DscREH", "NumCNPJDistribuidora", "DatInicioVigencia", "DatFimVigencia",
                "DscBaseTarifaria", "DscSubGrupo", "DscModalidadeTarifaria", "DscClasse", "DscSubClasse",
                "DscDetalhe", "NomPostoTarifario", "DscUnidadeTerciaria", "VlrTUSD", "VlrTE",
            )
        }
        rows.append({
            "source_row_id": int(row_id),
            "distributor": str(row.get("SigAgente")).strip(),
            "tariff_class": tariff_class[:80],
            "modality": modality[:80],
            "value_brl_kwh": str(value.quantize(Decimal("0.000001"))),
            "valid_from": start.isoformat(),
            "valid_until": end.isoformat() if end else None,
            "source_reference": SOURCE_URL,
            "source_details": row_details,
            "unit_as_published": unit,
            "fetched_at": fetched_at.isoformat(),
            "price_scope": "TUSD + TE; antes de impostos e bandeiras tarifárias",
        })
        seen_ids.add(row_id)
    return rows


def fetch_cemig_application_rows(*, request_get=None, now: datetime | None = None) -> dict:
    """Consulta paginada das tarifas homologadas da CEMIG na API CKAN da ANEEL."""
    now = now or datetime.now(timezone.utc)
    request_get = request_get or httpx.get
    collected: list[dict] = []
    offset = 0
    total = None
    while total is None or offset < total:
        response = request_get(API_URL, params={
            "resource_id": RESOURCE_ID,
            "q": "CEMIG",
            "limit": PAGE_SIZE,
            "offset": offset,
        }, timeout=httpx.Timeout(20.0, connect=5.0))
        response.raise_for_status()
        body = response.content
        if len(body) > MAX_RESPONSE_BYTES:
            raise AneelTariffError("A resposta da fonte tarifária excede o limite de segurança.")
        try:
            payload = response.json()
        except ValueError as exc:
            raise AneelTariffError("A fonte da ANEEL retornou uma resposta inválida.") from exc
        result = payload.get("result") if isinstance(payload, dict) and payload.get("success") is True else None
        if not isinstance(result, dict) or not isinstance(result.get("records"), list):
            raise AneelTariffError("A resposta da ANEEL não corresponde ao catálogo de tarifas esperado.")
        page = result["records"]
        total = result.get("total")
        if not isinstance(total, int) or total < 0:
            raise AneelTariffError("A ANEEL não retornou contagem válida para a consulta.")
        collected.extend(page)
        offset += len(page)
        if not page or len(collected) >= MAX_ROWS:
            break
    if total is not None and total > MAX_ROWS and offset >= MAX_ROWS:
        raise AneelTariffError("A consulta excedeu o limite de registros; nenhum catálogo parcial será usado.")
    rows = parse_cemig_application_rows(collected, fetched_at=now)
    if not rows:
        raise AneelTariffError("A fonte respondeu, mas não há tarifas convencionais CEMIG compatíveis com o cálculo atual.")
    return {
        "source": "ANEEL — tarifas homologadas das distribuidoras",
        "source_reference": SOURCE_URL,
        "fetched_at": now.isoformat(),
        "records": rows,
    }


def _resolve_published_rate(amount: Decimal, header_unit: str, unit_row: str) -> Decimal | None:
    """Converte o valor publicado na tabela da CEMIG para R$/kWh."""
    header = _normalized(header_unit).replace(" ", "")
    row = _normalized(unit_row).replace(" ", "")
    per_kwh_label = "r$/kwh" in header or "r$/kwh" in row
    per_mwh_label = "r$/1000kwh" in row or "r$/mwh" in row or "r$/1000kwh" in header or "r$/mwh" in header
    if not (per_kwh_label or per_mwh_label):
        return None
    if amount < MAX_RATE_PER_KWH:
        rate = amount
    elif per_mwh_label:
        rate = amount / Decimal(1000)
    else:
        return None
    return rate.quantize(Decimal("0.000001")) if rate > 0 else None


def _current_month_bounds(moment: datetime) -> tuple[date, date]:
    local = moment.astimezone(ZoneInfo("America/Sao_Paulo")).date()
    return local.replace(day=1), local.replace(day=monthrange(local.year, local.month)[1])


def parse_cemig_b2_rural_html(html_text: str, *, fetched_at: datetime | None = None) -> list[dict]:
    """Extrai os registros da tabela B2 Rural (4 bandeiras) a partir do HTML da CEMIG."""
    fetched_at = fetched_at or datetime.now(timezone.utc)
    if fetched_at.tzinfo is None or fetched_at.utcoffset() is None:
        raise ValueError("fetched_at must include a timezone")

    parser = _HtmlTableParser()
    parser.feed(html_text or "")
    records: list[dict] = []
    for table in parser.tables:
        if len(table) < 2 or not table[0]:
            continue
        title = table[0][0]
        normalized_title = _normalized(title)
        if not (normalized_title.startswith("b2") and "rural" in normalized_title
                and "geracao" not in normalized_title and "gd" not in normalized_title):
            continue
        headers, values = table[0], table[1]
        source_unit = values[0] if values else ""
        for index in range(1, min(len(headers), len(values))):
            header, raw_value = headers[index], values[index]
            try:
                amount = _decimal(raw_value)
            except AneelTariffError:
                continue
            if amount <= 0:
                continue
            normalized_flag = _normalized(header)
            flag_label = next(
                (label for token, label in (
                    ("verde", "Bandeira verde"),
                    ("amarela", "Bandeira amarela"),
                    ("vermelha 1", "Bandeira vermelha 1"),
                    ("vermelha 2", "Bandeira vermelha 2"),
                ) if token in normalized_flag),
                f"Faixa {index}",
            )
            header_unit = header
            unit_conflict = "r$/kwh" in _normalized(header_unit) and "r$/1000 kwh" in _normalized(source_unit)
            value_brl_kwh = _resolve_published_rate(amount, header_unit, source_unit)
            valid_from, valid_until = _current_month_bounds(fetched_at)
            records.append({
                "source_row_id": 200 + index,
                "flag_key": tariff_flag_key(flag_label),
                "distributor": "CEMIG-D",
                "tariff_class": "B2 Rural (tarifa-base)",
                "modality": "Convencional - " + flag_label[:65],
                "value_brl_kwh": str(value_brl_kwh) if value_brl_kwh is not None else None,
                "published_value": str(amount.quantize(Decimal("0.000001"))),
                "valid_from": valid_from.isoformat() if value_brl_kwh is not None else None,
                "valid_until": valid_until.isoformat() if value_brl_kwh is not None else None,
                "source_reference": CEMIG_TARIFFS_URL,
                "source_details": {
                    "table": title, "flag": header, "unit_row": source_unit,
                    "header_unit": header_unit, "raw_value": raw_value,
                    "scraped_from": CEMIG_TARIFFS_URL,
                },
                "unit_as_published": source_unit,
                "unit_conflict": unit_conflict,
                "import_allowed": value_brl_kwh is not None,
                "fetched_at": fetched_at.isoformat(),
                "price_scope": f"{flag_label}; tarifa vigente na data da coleta; antes de impostos",
            })
        if records:
            break
    if not records:
        raise AneelTariffError("The B2 Rural table was not found on the CEMIG tariffs page.")
    return records


def scrape_cemig_b2_rural_tariffs(*, request_get=None, now: datetime | None = None) -> dict:
    """Executa o web scraping da página de tarifas vigentes da CEMIG e retorna JSON estruturado."""
    now = now or datetime.now(timezone.utc)
    request_get = request_get or httpx.get
    response = request_get(
        CEMIG_TARIFFS_URL,
        timeout=httpx.Timeout(20.0, connect=5.0),
        follow_redirects=True,
    )
    response.raise_for_status()
    body = response.content
    if len(body) > MAX_RESPONSE_BYTES:
        raise AneelTariffError("A resposta da página da CEMIG excede o limite de segurança.")
    html_text = body.decode("utf-8", errors="replace")
    rows = parse_cemig_b2_rural_html(html_text, fetched_at=now)
    flags = {
        row["flag_key"]: row["value_brl_kwh"]
        for row in rows
        if row.get("flag_key") and row.get("value_brl_kwh") is not None
    }
    return {
        "source": "CEMIG - Tarifas vigentes B2 Rural",
        "source_reference": CEMIG_TARIFFS_URL,
        "fetched_at": now.isoformat(),
        "flags": flags,
        "records": rows,
    }
