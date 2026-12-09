"""Synthetic PDF tests only; no real permit documents or OCR precision claims."""
from io import BytesIO
from types import SimpleNamespace

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, NumberObject

from app.scrappings.pdf_scrapping_outorga import parse_portuguese_date, parse_validity_years, scrape_outorga_pdf
from app.services.permit_pdf import inspect_pdf


def synthetic_scan_pdf():
    writer = PdfWriter()
    page = writer.add_blank_page(width=200, height=200)
    image = DecodedStreamObject()
    image.set_data(b"\x00\x00\x00")
    image.update({
        NameObject("/Type"): NameObject("/XObject"),
        NameObject("/Subtype"): NameObject("/Image"),
        NameObject("/Width"): NumberObject(1),
        NameObject("/Height"): NumberObject(1),
        NameObject("/ColorSpace"): NameObject("/DeviceRGB"),
        NameObject("/BitsPerComponent"): NumberObject(8),
    })
    image_ref = writer._add_object(image)
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/XObject"): DictionaryObject({NameObject("/Im0"): image_ref})
    })
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def test_synthetic_scanned_pdf_reports_ocr_unavailable_when_not_configured():
    config = SimpleNamespace(ocr_enabled=False, ocr_tesseract_command="", ocr_pdf_renderer_command="")
    status, extracted_text, fields = inspect_pdf(synthetic_scan_pdf(), "application/pdf", ocr_config=config)
    assert status == "ocr_unavailable"
    assert extracted_text == ""
    assert all(field["status"] == "não localizado" for field in fields.values())


def test_synthetic_scanned_pdf_does_not_invent_fields():
    status, extracted_text, fields = inspect_pdf(synthetic_scan_pdf(), "application/pdf")
    assert status == "ocr_unavailable"
    assert not extracted_text
    assert all(field["value"] is None for field in fields.values())


def test_scrape_outorga_pdf_extracts_metadata_dates_and_12x5_matrix():
    page1 = "\n".join([
        "OUTORGA nº",
        "1675, DE  3 DE NOVEMBRO DE 2026",
        "Documento nº 02500.015823/2026-71",
        "Nos termos do artigo 12 da Lei nº 9.433",
        "Tipo de ato: Outorga de Direito de Uso de Recursos Hídricos",
        "Usuário de Recursos Hídricos: PREDIAL JM IMOBILIARIA E PARTICIPACOES S.A.",
        "CPF/CNPJ: 09.316.401/0001-20",
        "Tipo de pedido: ALTERAÇÃO DE OUTORGA",
        "Ato anterior: 847/2016",
        "Finalidade: Irrigação",
        "Tipo de interferência: Captação",
        "Código da interferência: 107807",
        "Corpo hídrico: UHE Três Marias",
        "Domínio: FEDERAL",
        "Município/UF: Morada Nova de Minas/MG",
        "Coordenadas geográficas: S 18° 51' 5.00'', W 45° 16' 52.00''",
        "Vigência: 10 ano(s)",
    ])
    page2 = "\n".join([
        "Anexo - Dados técnicos - Deferimento - Irrigação",
        "Ponto de Interferência",
        "Código da Interferência:",
        "107807",
        "Tipo de Interferência:",
        "Captação",
        "Município/UF:",
        "Morada Nova de Minas/MG",
        "Dominialidade:",
        "Federal",
        "Nome do Corpo Hídrico:",
        "UHE Três Marias",
        "Tipo de Corpo Hídrico:",
        "Espelho d'água",
        "Coordenadas Geográficas:",
        "S 18° 51' 5,00'' W 45° 16' 52,00''",
        "Dados da Finalidade",
        "Área irrigada total (ha):",
        "321,00",
        "Demanda",
        "Mês",
        "Vazão (m³/h)",
        "Horas/dia",
        "Dias/mês",
        "Volume Máximo",
        "(m³/mês)",
        "Janeiro", "1.050,00", "8", "10", "84.000,00",
        "Fevereiro", "1.050,00", "8", "9", "75.600,00",
        "Março", "1.050,00", "15", "14", "220.500,00",
        "Abril", "1.050,00", "18", "28", "529.200,00",
        "Maio", "1.050,00", "15", "18", "283.500,00",
        "Junho", "1.050,00", "15", "18", "283.500,00",
        "Julho", "1.050,00", "15", "26", "409.500,00",
        "Agosto", "1.050,00", "22", "31", "716.100,00",
        "Setembro", "1.050,00", "15", "26", "409.500,00",
        "Outubro", "1.050,00", "15", "21", "330.750,00",
        "Novembro", "1.050,00", "15", "17", "267.750,00",
        "Dezembro", "1.050,00", "15", "17", "267.750,00",
    ])
    scraped = scrape_outorga_pdf(b"", [page1, page2])
    assert scraped["permit_number"] == "1675"
    assert scraped["issued_on"] == "2026-11-03"
    assert scraped["valid_from"] == "2026-11-03"
    assert scraped["valid_until"] == "2036-11-03"
    assert scraped["validity_years"] == 10
    assert scraped["interference_code"] == "107807"
    assert scraped["water_body"] == "UHE Três Marias"
    assert scraped["municipality"] == "Morada Nova de Minas"
    assert scraped["state"] == "MG"
    assert scraped["irrigated_area_ha"] == "321"
    assert scraped["suggested_name"] == "Outorga Nº 1675 - UHE Três Marias"
    assert len(scraped["matrix"]) == 12
    assert scraped["matrix"][0] == ["Janeiro", "1.050,00", "8", "10", "84.000,00"]
    assert len(scraped["demands"]) == 12
    assert scraped["demands"][0]["max_flow_m3_h"] == "1050"
    assert scraped["demands"][0]["daily_hours"] == "8"
    assert scraped["demands"][0]["authorized_days"] == 10
    assert scraped["demands"][0]["monthly_volume_m3"] == "84000"
    assert scraped["demands"][7]["daily_hours"] == "22"
    assert scraped["demands"][7]["authorized_days"] == 31
    assert scraped["demands"][7]["monthly_volume_m3"] == "716100"


def test_parse_portuguese_date_and_validity_years_variants():
    assert parse_portuguese_date("3 de novembro de 2026").isoformat() == "2026-11-03"
    assert parse_portuguese_date("15 DE MARÇO DE 2025").isoformat() == "2025-03-15"
    assert parse_validity_years("10 ano(s)") == 10
    assert parse_validity_years("5 anos") == 5
