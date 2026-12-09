"""Módulos puros de extração de dados (web scraping e PDF scraping).

Cada módulo deste pacote tem responsabilidade única: buscar/ler a fonte bruta
(página HTML, API pública ou bytes de PDF) e devolver estruturas Python puras
serializáveis em JSON (`dict` / `list`), sem acoplamento com banco de dados,
sessão HTTP da aplicação ou componentes de interface.
"""
from app.scrappings.pdf_scrapping_outorga import (
    parse_portuguese_date,
    parse_validity_years,
    scrape_outorga_pdf,
)
from app.scrappings.web_scrapping_dadosMeteorologicos import (
    MeteorologyScrapingError,
    calcular_radiacao_extraterrestre_fao56,
    calcular_radiacao_solar_fao56,
    coletar_historico_meteorologico,
)
from app.scrappings.web_scrapping_tarifaCemig import (
    CEMIG_TARIFFS_URL,
    SOURCE_URL as ANEEL_TARIFF_SOURCE_URL,
    AneelTariffError,
    fetch_cemig_application_rows,
    parse_cemig_application_rows,
    parse_cemig_b2_rural_html,
    scrape_cemig_b2_rural_tariffs,
    tariff_flag_key,
)

__all__ = [
    "ANEEL_TARIFF_SOURCE_URL",
    "AneelTariffError",
    "CEMIG_TARIFFS_URL",
    "MeteorologyScrapingError",
    "calcular_radiacao_extraterrestre_fao56",
    "calcular_radiacao_solar_fao56",
    "coletar_historico_meteorologico",
    "fetch_cemig_application_rows",
    "parse_cemig_application_rows",
    "parse_cemig_b2_rural_html",
    "parse_portuguese_date",
    "parse_validity_years",
    "scrape_cemig_b2_rural_tariffs",
    "scrape_outorga_pdf",
    "tariff_flag_key",
]
