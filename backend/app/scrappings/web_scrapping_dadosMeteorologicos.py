"""Extrator puro de dados meteorológicos diários via web scraping (Meteostat + FAO-56).

Responsabilidade única: localizar a estação meteorológica mais próxima a partir
do município e UF informados (com fallback para polo climático regional do IBGE),
coletar os lotes horários renderizados via Playwright + BeautifulSoup e devolver
um dicionário estruturado (serializável em JSON) com o relatório diário das
7 variáveis meteorológicas + radiação solar FAO-56 (MJ/m²/dia).

Nenhum dado é gravado em banco de dados por este módulo.
"""
from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import date, datetime, timedelta
import math
import re
import sys
from typing import Callable
import unicodedata
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
import httpx
from playwright.async_api import BrowserContext, Page, async_playwright

URL_METEOSTAT = "https://meteostat.net"
OPERATIONAL_TZ = ZoneInfo("America/Sao_Paulo")


class MeteorologyScrapingError(RuntimeError):
    """Erro durante a localização da estação ou coleta dos blocos meteorológicos."""


def _normalizar_texto(texto: str) -> str:
    """Remove acentos, converte para minúsculas e padroniza espaços."""
    sem_acentos = "".join(
        c for c in unicodedata.normalize("NFD", (texto or "").strip())
        if unicodedata.category(c) != "Mn"
    )
    return re.sub(r"\s+", " ", sem_acentos.lower())


def _gerar_slug(municipio: str) -> str:
    """Converte o nome do município em slug de URL (ex.: 'Monte Carmelo' -> 'monte-carmelo')."""
    normalizado = _normalizar_texto(municipio)
    return re.sub(r"[^a-z0-9]+", "-", normalizado).strip("-")


def _extrair_numero(texto: str) -> float | None:
    """Extrai o primeiro valor numérico (inteiro ou decimal) de uma célula HTML."""
    if not texto or "—" in texto:
        return None
    match = re.search(r"-?\d+(?:[.,]\d+)?", texto)
    if not match:
        return None
    return float(match.group(0).replace(",", "."))


def _buscar_polo_regional_ibge(municipio: str, uf: str) -> list[str]:
    """Para municípios sem página própria no Meteostat, consulta os polos regionais no IBGE."""
    url = f"https://servicodados.ibge.gov.br/api/v1/localidades/estados/{uf.strip().upper()}/municipios"
    try:
        resp = httpx.get(url, timeout=10.0)
        if resp.status_code != 200:
            return []
        payload = resp.json()
    except Exception:
        return []

    alvo = _normalizar_texto(municipio)
    candidatos: list[str] = []
    for item in payload:
        if _normalizar_texto(item.get("nome", "")) == alvo:
            reg_imediata = (item.get("regiao-imediata") or {}).get("nome")
            microrregiao = (item.get("microrregiao") or {}).get("nome")
            for nome_polo in (reg_imediata, microrregiao):
                if nome_polo:
                    for parte in re.split(r"[-/]", nome_polo):
                        limpo = parte.strip()
                        if limpo and limpo not in candidatos:
                            candidatos.append(limpo)
            break
    return candidatos


async def _bloquear_recursos_pesados(page: Page) -> None:
    """Bloqueia imagens, fontes e mapas de fundo para acelerar o scraping em múltiplos blocos."""
    await page.route("**/*.{png,jpg,jpeg,gif,woff,woff2,ttf}", lambda route: route.abort())
    await page.route("**/*carto*/**", lambda route: route.abort())
    await page.route("**/*openstreetmap*/**", lambda route: route.abort())


async def _resolver_caminho_meteostat(page: Page, municipio: str, uf: str) -> tuple[str, str]:
    """Localiza a página da cidade/estação mais próxima no Meteostat."""
    uf_upper = uf.strip().upper()

    async def tentar_localizar(nome_cidade: str) -> tuple[str, str] | None:
        alvo_norm = _normalizar_texto(nome_cidade)

        await page.goto(f"{URL_METEOSTAT}/pt/", wait_until="networkidle", timeout=30000)
        campo_busca = page.locator("input#search")
        await campo_busca.click()
        await campo_busca.fill("")
        await campo_busca.type(nome_cidade, delay=35)
        await page.wait_for_timeout(1400)

        rota_place_br = None
        rota_estacao_uf = None

        for item in await page.locator("a.search-result").all():
            href = await item.get_attribute("href") or ""
            texto = (await item.inner_text()).strip().replace("\n", " ")
            texto_norm = _normalizar_texto(texto)

            tem_bandeira_br = False
            bandeira = item.locator("img.country-flag")
            if await bandeira.count():
                src_flag = await bandeira.get_attribute("src") or ""
                tem_bandeira_br = src_flag.endswith("/br.svg")

            if not tem_bandeira_br and "/br/" not in href:
                continue

            if "/station/" in href and f", {uf_upper.lower()}" in texto_norm and alvo_norm in texto_norm:
                if not rota_estacao_uf:
                    rota_estacao_uf = (href, f"{nome_cidade} - {uf_upper}")

            if "/place/br/" in href and (texto_norm == alvo_norm or texto_norm.startswith(alvo_norm)):
                if not rota_place_br:
                    rota_place_br = (href, f"{nome_cidade} - {uf_upper}")

        if rota_place_br:
            return rota_place_br
        if rota_estacao_uf:
            return rota_estacao_uf

        caminho_slug = f"/pt/place/br/{_gerar_slug(nome_cidade)}"
        await page.goto(f"{URL_METEOSTAT}{caminho_slug}", wait_until="networkidle", timeout=25000)
        titulo_pag = await page.title()
        if "Página não encontrada" not in titulo_pag and await page.locator("h1").count() > 0:
            nome_h1 = (await page.locator("h1").first.inner_text()).strip()
            return caminho_slug, f"{nome_h1} - {uf_upper}"

        return None

    resultado = await tentar_localizar(municipio)
    if resultado:
        return resultado

    for polo in _buscar_polo_regional_ibge(municipio, uf_upper):
        resultado_polo = await tentar_localizar(polo)
        if resultado_polo:
            caminho_polo, _ = resultado_polo
            return caminho_polo, f"{polo} - {uf_upper} (polo climático de {municipio.strip()})"

    raise MeteorologyScrapingError(
        f"Não foi possível localizar estação meteorológica para '{municipio.strip()} - {uf_upper}'."
    )


async def _carregar_tabela_completa(page: Page) -> str:
    """Abre a visualização em Tabela e rola até carregar todas as linhas horárias do bloco."""
    botao_tabela = page.locator("button.view-switch-option", has_text="Tabela")
    await botao_tabela.wait_for(state="visible", timeout=20000)
    await botao_tabela.click()
    await page.wait_for_selector("table tbody tr", timeout=20000)

    linhas_anteriores = 0
    for _ in range(150):
        linhas_atuais = await page.locator("table tbody tr").count()
        if linhas_atuais == linhas_anteriores and linhas_atuais > 0:
            await page.wait_for_timeout(180)
            if await page.locator("table tbody tr").count() == linhas_atuais:
                break
        linhas_anteriores = linhas_atuais
        await page.locator("table tbody tr").last.scroll_into_view_if_needed()
        await page.wait_for_timeout(45)

    return await page.content()


def _extrair_metadados_pagina(soup: BeautifulSoup) -> dict:
    """Extrai coordenadas geográficas e altitude exibidas na página da estação/município."""
    texto_completo = soup.get_text(" ", strip=True)
    altitude_m = None
    coordenadas = None

    m_alt = re.search(r"Altitude:\s*(-?\d+(?:[.,]\d+)?)\s*m", texto_completo)
    if m_alt:
        altitude_m = float(m_alt.group(1).replace(",", "."))

    m_coord = re.search(r"Coordenadas:\s*(-?\d+\.\d+)\s*,\s*(-?\d+\.\d+)", texto_completo)
    if m_coord:
        coordenadas = {"latitude": float(m_coord.group(1)), "longitude": float(m_coord.group(2))}

    return {"altitude_m": altitude_m, "coordenadas": coordenadas}


def _parsear_tabela_historica(soup: BeautifulSoup) -> tuple[list[dict], list[dict]]:
    """Lê a tabela HTML renderizada e consolida médias/totais diários das variáveis."""
    tabela = soup.find("table")
    if not tabela or not tabela.find("thead") or not tabela.find("tbody"):
        return [], []

    cabecalhos = [
        th.get_text(" ", strip=True).upper()
        for th in tabela.find("thead").find_all("th")
    ]
    linhas_brutas = [
        [cel.get_text(" ", strip=True) for cel in tr.find_all(["th", "td"])]
        for tr in tabela.find("tbody").find_all("tr")
    ]
    idx = {nome: i for i, nome in enumerate(cabecalhos)}

    if "H" in idx and "TEMP" in idx:
        registros_horarios = []
        agrupado_dia = defaultdict(list)

        for vals in linhas_brutas:
            if len(vals) < len(cabecalhos):
                continue
            data_str = vals[idx["DATA"]]
            hora_str = f"{vals[idx['H']].zfill(2)}:00"
            chuva_val = _extrair_numero(vals[idx["PRCP"]]) if "PRCP" in idx else 0.0
            item = {
                "data": data_str,
                "hora": hora_str,
                "temperatura_c": _extrair_numero(vals[idx["TEMP"]]),
                "chuva_mm": chuva_val if chuva_val is not None else 0.0,
                "umidade_pct": _extrair_numero(vals[idx["RHUM"]]) if "RHUM" in idx else None,
                "ponto_orvalho_c": _extrair_numero(vals[idx["DWPT"]]) if "DWPT" in idx else None,
                "vento_medio_kmh": _extrair_numero(vals[idx["WSPD"]]) if "WSPD" in idx else None,
                "pressao_hpa": _extrair_numero(vals[idx["PRES"]]) if "PRES" in idx else None,
            }
            registros_horarios.append(item)
            agrupado_dia[data_str].append(item)

        relatorio_diario = []
        for data_str, horas in sorted(agrupado_dia.items()):
            temps = [h["temperatura_c"] for h in horas if h["temperatura_c"] is not None]
            umids = [h["umidade_pct"] for h in horas if h["umidade_pct"] is not None]
            orvalhos = [h["ponto_orvalho_c"] for h in horas if h["ponto_orvalho_c"] is not None]
            ventos = [h["vento_medio_kmh"] for h in horas if h["vento_medio_kmh"] is not None]
            pressoes = [h["pressao_hpa"] for h in horas if h["pressao_hpa"] is not None]

            relatorio_diario.append({
                "data": data_str,
                "temp_media_c": round(sum(temps) / len(temps), 1) if temps else None,
                "temp_max_c": round(max(temps), 1) if temps else None,
                "temp_min_c": round(min(temps), 1) if temps else None,
                "chuva_mm": round(sum(h["chuva_mm"] or 0.0 for h in horas), 1),
                "umidade_media_pct": round(sum(umids) / len(umids), 1) if umids else None,
                "ponto_orvalho_medio_c": round(sum(orvalhos) / len(orvalhos), 1) if orvalhos else None,
                "vento_medio_kmh": round(sum(ventos) / len(ventos), 1) if ventos else None,
                "pressao_media_hpa": round(sum(pressoes) / len(pressoes), 1) if pressoes else None,
            })

        return registros_horarios, relatorio_diario

    col_data = "DATE" if "DATE" in idx else cabecalhos[0]
    relatorio_diario = []
    for vals in linhas_brutas:
        if len(vals) < len(cabecalhos):
            continue
        chuva_val = _extrair_numero(vals[idx["PRCP"]]) if "PRCP" in idx else 0.0
        t_avg = _extrair_numero(vals[idx["TAVG"]]) if "TAVG" in idx else None
        t_min = _extrair_numero(vals[idx["TMIN"]]) if "TMIN" in idx else None
        t_max = _extrair_numero(vals[idx["TMAX"]]) if "TMAX" in idx else None
        relatorio_diario.append({
            "data": vals[idx[col_data]],
            "temp_media_c": t_avg,
            "temp_max_c": t_max,
            "temp_min_c": t_min,
            "chuva_mm": chuva_val if chuva_val is not None else 0.0,
            "umidade_media_pct": None,
            "ponto_orvalho_medio_c": None,
            "vento_medio_kmh": _extrair_numero(vals[idx["WSPD"]]) if "WSPD" in idx else None,
            "pressao_media_hpa": _extrair_numero(vals[idx["PRES"]]) if "PRES" in idx else None,
        })
    return [], relatorio_diario


def calcular_radiacao_extraterrestre_fao56(data_str: str, latitude_graus: float) -> float:
    """Calcula a radiação extraterrestre diária Ra (MJ/m²/dia, FAO-56 Eq. 21)."""
    dia_ano = date.fromisoformat(data_str).timetuple().tm_yday
    phi = math.radians(latitude_graus)
    dr = 1.0 + 0.033 * math.cos((2.0 * math.pi / 365.0) * dia_ano)
    delta = 0.409 * math.sin((2.0 * math.pi / 365.0) * dia_ano - 1.39)
    cos_ws = max(-1.0, min(1.0, -math.tan(phi) * math.tan(delta)))
    ws = math.acos(cos_ws)
    return (
        (24.0 * 60.0 / math.pi)
        * 0.0820
        * dr
        * (ws * math.sin(phi) * math.sin(delta) + math.cos(phi) * math.cos(delta) * math.sin(ws))
    )


def calcular_radiacao_solar_fao56(
    data_str: str,
    temp_max_c: float,
    temp_min_c: float,
    latitude_graus: float,
    altitude_m: float | None = None,
    k_rs: float = 0.16,
) -> float:
    """Estima a Radiação Solar Global diária (Rs, em MJ/m²/dia) pelo método FAO-56."""
    ra = calcular_radiacao_extraterrestre_fao56(data_str, latitude_graus)
    z = altitude_m if altitude_m is not None else 0.0
    rso = (0.75 + 2e-5 * z) * ra
    amplitude = max(temp_max_c - temp_min_c, 0.0)
    rs = min(k_rs * math.sqrt(amplitude) * ra, rso)
    return round(rs, 2)


def _dividir_intervalo(inicio: date, fim: date, tamanho_bloco_dias: int = 10) -> list[tuple[date, date]]:
    """Divide o intervalo em blocos de até 10 dias para preservar variáveis horárias completas."""
    blocos = []
    cursor = inicio
    while cursor <= fim:
        fim_bloco = min(cursor + timedelta(days=tamanho_bloco_dias - 1), fim)
        blocos.append((cursor, fim_bloco))
        cursor = fim_bloco + timedelta(days=1)
    return blocos


async def _raspar_bloco_com_retry(
    contexto: BrowserContext,
    semaforo: asyncio.Semaphore,
    caminho_local: str,
    inicio_bloco: date,
    fim_bloco: date,
    extrair_meta: bool,
    on_block_done: Callable[[date, date], None] | None = None,
) -> tuple[list[dict], list[dict], dict | None]:
    """Raspa um bloco de até 10 dias em uma aba dedicada com retry automático."""
    url_bloco = f"{URL_METEOSTAT}{caminho_local}?t={inicio_bloco.isoformat()}/{fim_bloco.isoformat()}"

    async with semaforo:
        ultimo_erro = None
        for tentativa in range(1, 3):
            pagina = await contexto.new_page()
            try:
                await _bloquear_recursos_pesados(pagina)
                await pagina.goto(url_bloco, wait_until="domcontentloaded", timeout=30000)
                html_renderizado = await _carregar_tabela_completa(pagina)
                soup = BeautifulSoup(html_renderizado, "html.parser")
                meta = _extrair_metadados_pagina(soup) if extrair_meta else None
                horarios, diarios = _parsear_tabela_historica(soup)
                if on_block_done is not None:
                    on_block_done(inicio_bloco, fim_bloco)
                return horarios, diarios, meta
            except Exception as erro:
                ultimo_erro = erro
                if tentativa < 2:
                    await asyncio.sleep(1.0)
            finally:
                await pagina.close()

        raise MeteorologyScrapingError(f"Falha ao coletar período {inicio_bloco}..{fim_bloco}: {ultimo_erro}")


async def _coletar_historico_async(
    municipio: str,
    uf: str,
    inicio: date,
    fim: date,
    concorrencia: int,
    fallback_latitude: float | None = None,
    on_progress: Callable[[dict], None] | None = None,
) -> dict:
    blocos_datas = _dividir_intervalo(inicio, fim, tamanho_bloco_dias=10)
    total_blocos = len(blocos_datas)
    concluidos = 0

    if on_progress is not None:
        on_progress({
            "stage": "locating_station",
            "requested_city": municipio.strip(),
            "requested_state": uf.strip().upper(),
            "localidade_referencia": None,
            "url_fonte": None,
            "completed_blocks": 0,
            "total_blocks": total_blocos,
        })

    async with async_playwright() as p:
        navegador = await p.chromium.launch(headless=True)
        contexto = await navegador.new_context(locale="pt-BR", viewport={"width": 1440, "height": 900})
        try:
            pagina_busca = await contexto.new_page()
            try:
                await _bloquear_recursos_pesados(pagina_busca)
                caminho_local, localidade_ref = await _resolver_caminho_meteostat(pagina_busca, municipio, uf)
            finally:
                await pagina_busca.close()

            url_fonte_principal = f"{URL_METEOSTAT}{caminho_local}?t={inicio.isoformat()}/{fim.isoformat()}"

            if on_progress is not None:
                on_progress({
                    "stage": "scraping_blocks",
                    "requested_city": municipio.strip(),
                    "requested_state": uf.strip().upper(),
                    "localidade_referencia": localidade_ref,
                    "url_fonte": url_fonte_principal,
                    "completed_blocks": 0,
                    "total_blocks": total_blocos,
                })

            def registrar_bloco(ini_b: date, fim_b: date) -> None:
                nonlocal concluidos
                concluidos += 1
                if on_progress is not None:
                    on_progress({
                        "stage": "scraping_blocks",
                        "requested_city": municipio.strip(),
                        "requested_state": uf.strip().upper(),
                        "localidade_referencia": localidade_ref,
                        "url_fonte": url_fonte_principal,
                        "completed_blocks": concluidos,
                        "total_blocks": total_blocos,
                        "last_range": f"{ini_b.isoformat()} a {fim_b.isoformat()}",
                    })

            semaforo = asyncio.Semaphore(concorrencia)
            tarefas = [
                _raspar_bloco_com_retry(
                    contexto=contexto,
                    semaforo=semaforo,
                    caminho_local=caminho_local,
                    inicio_bloco=ini_b,
                    fim_bloco=fim_b,
                    extrair_meta=(idx == 1),
                    on_block_done=registrar_bloco,
                )
                for idx, (ini_b, fim_b) in enumerate(blocos_datas, start=1)
            ]
            resultados_blocos = await asyncio.gather(*tarefas)
        finally:
            await contexto.close()
            await navegador.close()

    mapa_horarios: dict[tuple[str, str], dict] = {}
    mapa_diario: dict[str, dict] = {}
    metadados: dict = {"altitude_m": None, "coordenadas": None}

    for hor_b, dia_b, meta_b in resultados_blocos:
        if meta_b:
            metadados = meta_b
        for h in hor_b:
            mapa_horarios[(h["data"], h["hora"])] = h
        for d in dia_b:
            mapa_diario[d["data"]] = d

    registros_horarios = [mapa_horarios[chave] for chave in sorted(mapa_horarios)]
    relatorio_diario = [mapa_diario[dt] for dt in sorted(mapa_diario)]

    temps_por_dia: dict[str, list[float]] = defaultdict(list)
    for h in registros_horarios:
        if h["temperatura_c"] is not None:
            temps_por_dia[h["data"]].append(h["temperatura_c"])

    latitude = (metadados.get("coordenadas") or {}).get("latitude")
    if latitude is None:
        latitude = fallback_latitude
    altitude_m = metadados.get("altitude_m")

    for dia in relatorio_diario:
        temps_dia = temps_por_dia.get(dia["data"], [])
        t_max = max(temps_dia) if temps_dia else dia.get("temp_max_c")
        t_min = min(temps_dia) if temps_dia else dia.get("temp_min_c")
        if latitude is not None and t_max is not None and t_min is not None:
            dia["radiacao_solar_mj_m2"] = calcular_radiacao_solar_fao56(
                data_str=dia["data"],
                temp_max_c=t_max,
                temp_min_c=t_min,
                latitude_graus=latitude,
                altitude_m=altitude_m,
            )
        else:
            dia["radiacao_solar_mj_m2"] = None

    temps_med = [d["temp_media_c"] for d in relatorio_diario if d["temp_media_c"] is not None]
    umids = [d["umidade_media_pct"] for d in relatorio_diario if d["umidade_media_pct"] is not None]
    orvalhos = [d["ponto_orvalho_medio_c"] for d in relatorio_diario if d["ponto_orvalho_medio_c"] is not None]
    ventos = [d["vento_medio_kmh"] for d in relatorio_diario if d["vento_medio_kmh"] is not None]
    pressoes = [d["pressao_media_hpa"] for d in relatorio_diario if d["pressao_media_hpa"] is not None]
    radiacoes = [d["radiacao_solar_mj_m2"] for d in relatorio_diario if d["radiacao_solar_mj_m2"] is not None]

    resumo_periodo = {
        "data_inicio": inicio.isoformat(),
        "data_fim": fim.isoformat(),
        "dias_analisados": len(relatorio_diario),
        "temp_media_c": round(sum(temps_med) / len(temps_med), 1) if temps_med else None,
        "chuva_acumulada_mm": round(sum(d["chuva_mm"] or 0.0 for d in relatorio_diario), 1),
        "umidade_media_pct": round(sum(umids) / len(umids), 1) if umids else None,
        "ponto_orvalho_medio_c": round(sum(orvalhos) / len(orvalhos), 1) if orvalhos else None,
        "vento_medio_kmh": round(sum(ventos) / len(ventos), 1) if ventos else None,
        "pressao_media_hpa": round(sum(pressoes) / len(pressoes), 1) if pressoes else None,
        "radiacao_solar_media_mj_m2": round(sum(radiacoes) / len(radiacoes), 2) if radiacoes else None,
    }

    return {
        "municipio_solicitado": municipio.strip(),
        "uf": uf.strip().upper(),
        "localidade_referencia": localidade_ref,
        "url_fonte": url_fonte_principal,
        "coletado_em": datetime.now(OPERATIONAL_TZ).isoformat(),
        "altitude_m": metadados["altitude_m"],
        "coordenadas": metadados["coordenadas"],
        "resumo_periodo": resumo_periodo,
        "relatorio_diario": relatorio_diario,
    }


def _executar_corrotina_isolada(coro):
    """Executa a corrotina Playwright em um event loop isolado compatível com subprocessos no Windows."""
    if sys.platform == "win32":
        loop = asyncio.ProactorEventLoop()
    else:
        loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def coletar_historico_meteorologico(
    municipio: str,
    uf: str,
    data_inicio: str | None = None,
    data_fim: str | None = None,
    dias_passados: int | None = None,
    concorrencia: int = 4,
    fallback_latitude: float | None = None,
    on_progress: Callable[[dict], None] | None = None,
) -> dict:
    """Coleta o relatório meteorológico diário do município/UF e retorna dicionário JSON-ready."""
    hoje = datetime.now(OPERATIONAL_TZ).date()
    fim = date.fromisoformat(data_fim) if data_fim else hoje

    if data_inicio:
        inicio = date.fromisoformat(data_inicio)
    elif dias_passados is not None:
        inicio = fim - timedelta(days=max(dias_passados - 1, 0))
    else:
        inicio = date(fim.year, 1, 1)

    if fim > hoje:
        fim = hoje
    if inicio > fim:
        raise ValueError("data_inicio não pode ser posterior a data_fim.")

    return _executar_corrotina_isolada(
        _coletar_historico_async(
            municipio=municipio,
            uf=uf,
            inicio=inicio,
            fim=fim,
            concorrencia=max(1, concorrencia),
            fallback_latitude=fallback_latitude,
            on_progress=on_progress,
        )
    )
