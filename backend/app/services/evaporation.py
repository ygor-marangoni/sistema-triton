"""Cálculo diário e mensal de evaporação (Penman / FAO-56 + Balanço Hídrico) e
orquestração assíncrona em memória de coletas meteorológicas sob demanda.

Nenhum dado meteorológico coletado pelo scraping é persistido no banco de dados:
a coleta ocorre em tempo de execução e alimenta diretamente os cálculos.
"""
from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from decimal import Decimal
import math
import threading
import time
from typing import Callable
from uuid import uuid4
from zoneinfo import ZoneInfo

from app.scrappings.web_scrapping_dadosMeteorologicos import (
    calcular_radiacao_extraterrestre_fao56,
    coletar_historico_meteorologico,
)
from app.services.domain import reservoir_volume

OPERATIONAL_TZ = ZoneInfo("America/Sao_Paulo")
STEFAN_BOLTZMANN_MJ_K4_M2_DAY = 4.903e-9
LATENT_HEAT_VAPORIZATION_MJ_KG = 2.45
OPEN_WATER_ALBEDO = 0.08
REFERENCE_CROP_ALBEDO = 0.23
WIND_10M_TO_2M_FACTOR = 4.87 / math.log(67.8 * 10.0 - 5.42)


def reservoir_surface_area_m2(
    base_width: float | Decimal,
    base_length: float | Decimal,
    top_width: float | Decimal,
    top_length: float | Decimal,
    height: float | Decimal,
    level: float | Decimal,
) -> float:
    """Área da lâmina d'água A(z) em m² para tronco de prisma retangular inclinado."""
    bw, bl, tw, tl, h, z = (
        float(base_width),
        float(base_length),
        float(top_width),
        float(top_length),
        float(height),
        float(level),
    )
    if h <= 0:
        return 0.0
    z_clamped = max(0.0, min(h, z))
    ratio = z_clamped / h
    width_z = bw + (tw - bw) * ratio
    length_z = bl + (tl - bl) * ratio
    return width_z * length_z


def reservoir_volume_m3_float(
    base_width: float | Decimal,
    base_length: float | Decimal,
    top_width: float | Decimal,
    top_length: float | Decimal,
    height: float | Decimal,
    level: float | Decimal,
) -> float:
    """Volume armazenado V(z) em m³ para o nível z limitado a [0, height]."""
    h = float(height)
    if h <= 0:
        return 0.0
    z_clamped = max(0.0, min(h, float(level)))
    return float(
        reservoir_volume(
            Decimal(str(base_width)),
            Decimal(str(base_length)),
            Decimal(str(top_width)),
            Decimal(str(top_length)),
            Decimal(str(height)),
            Decimal(f"{z_clamped:.3f}"),
        )
    )


def _saturation_vapor_pressure_kpa(temp_c: float) -> float:
    return 0.6108 * math.exp((17.27 * temp_c) / (temp_c + 237.3))


def calculate_daily_evaporation_rates(
    day_weather: dict,
    *,
    latitude_deg: float | None,
    altitude_m: float | None = None,
) -> dict:
    """Calcula a lâmina evaporada diária (mm/dia) de água livre (Penman) e ET0 (FAO-56).

    Utiliza todas as variáveis diárias entregues pelo web scraping:
      - temp_media_c (°C)
      - umidade_media_pct (1..100%)
      - ponto_orvalho_medio_c (°C)
      - vento_medio_kmh (km/h a 10 m -> convertido para m/s a 2 m)
      - pressao_media_hpa (hPa -> kPa)
      - radiacao_solar_mj_m2 (MJ/m²/dia via FAO-56)
    """
    temp_c = day_weather.get("temp_media_c")
    rs = day_weather.get("radiacao_solar_mj_m2")
    if temp_c is None or rs is None:
        return {"evap_penman_mm": None, "et0_fao56_mm": None, "wind_2m_ms": None, "net_radiation_mj_m2": None}

    alt = float(altitude_m) if altitude_m is not None else 800.0
    pres_hpa = day_weather.get("pressao_media_hpa")
    if pres_hpa is not None and pres_hpa > 0:
        p_kpa = float(pres_hpa) / 10.0
    else:
        p_kpa = 101.3 * (((293.0 - 0.0065 * alt) / 293.0) ** 5.26)

    gamma = 0.000665 * p_kpa
    es = _saturation_vapor_pressure_kpa(float(temp_c))
    delta = (4098.0 * es) / ((float(temp_c) + 237.3) ** 2)

    dew_c = day_weather.get("ponto_orvalho_medio_c")
    rh_pct = day_weather.get("umidade_media_pct")
    if dew_c is not None:
        ea = _saturation_vapor_pressure_kpa(float(dew_c))
    elif rh_pct is not None:
        ea = es * (max(1.0, min(100.0, float(rh_pct))) / 100.0)
    else:
        ea = es * 0.65
    ea = max(0.01, min(es, ea))
    vpd = max(0.0, es - ea)

    wind_kmh = day_weather.get("vento_medio_kmh")
    u10_ms = (float(wind_kmh) / 3.6) if (wind_kmh is not None and wind_kmh >= 0) else 2.0
    u2_ms = u10_ms * WIND_10M_TO_2M_FACTOR

    lat = float(latitude_deg) if latitude_deg is not None else -18.72
    ra = calcular_radiacao_extraterrestre_fao56(day_weather["data"], lat)
    rso = max(0.1, (0.75 + 2e-5 * alt) * ra)
    rel_shortwave = max(0.25, min(1.0, float(rs) / rso))

    rnl = (
        STEFAN_BOLTZMANN_MJ_K4_M2_DAY
        * ((float(temp_c) + 273.16) ** 4)
        * (0.34 - 0.14 * math.sqrt(ea))
        * (1.35 * rel_shortwave - 0.35)
    )
    rn_water = max(0.0, (1.0 - OPEN_WATER_ALBEDO) * float(rs) - rnl)
    rn_crop = max(0.0, (1.0 - REFERENCE_CROP_ALBEDO) * float(rs) - rnl)

    # Equação combinada de Penman para superfície de água aberta (mm/dia)
    aero_term_mj = 6.43 * (1.0 + 0.536 * u2_ms) * vpd
    evap_penman_mm = max(
        0.0,
        (delta * rn_water + gamma * aero_term_mj) / (LATENT_HEAT_VAPORIZATION_MJ_KG * (delta + gamma)),
    )

    # Indicador complementar FAO-56 Penman-Monteith ET0 (mm/dia)
    et0_fao56_mm = max(
        0.0,
        (0.408 * delta * rn_crop + gamma * (900.0 / (float(temp_c) + 273.0)) * u2_ms * vpd)
        / (delta + gamma * (1.0 + 0.34 * u2_ms)),
    )

    return {
        "evap_penman_mm": round(evap_penman_mm, 3),
        "et0_fao56_mm": round(et0_fao56_mm, 3),
        "wind_2m_ms": round(u2_ms, 2),
        "net_radiation_mj_m2": round(rn_water, 2),
    }


def _to_local_date(dt: datetime | None) -> date | None:
    if dt is None:
        return None
    if dt.tzinfo is None or dt.utcoffset() is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(OPERATIONAL_TZ).date()


def _is_usable_reading(row) -> bool:
    source = str(getattr(row, "source", "") or "").strip().casefold()
    quality = str(getattr(row, "quality", "") or "").strip().casefold()
    if source in {"simulada", "test"}:
        return False
    if quality.startswith(("inconsistente", "inconclusiva", "rejeitada", "demonstra", "synthetic")):
        return False
    return True


def build_evaporation_dashboard(
    *,
    property_obj,
    reservoirs: list,
    level_readings_by_reservoir: dict[int, list],
    hydrometers: list,
    hydrometer_readings_by_meter: dict[int, list],
    weather_data: dict,
    selected_reservoir_id: int | None = None,
) -> dict:
    """Combina o resultado do scraping meteorológico com geometria, nível e hidrômetros."""
    daily_weather = weather_data.get("relatorio_diario") or []
    coords = weather_data.get("coordenadas") or {}
    lat_deg = coords.get("latitude")
    if lat_deg is None and getattr(property_obj, "latitude", None) is not None:
        lat_deg = float(property_obj.latitude)
    alt_m = weather_data.get("altitude_m")

    reservoir = None
    if reservoirs:
        if selected_reservoir_id is not None:
            reservoir = next((r for r in reservoirs if r.id == selected_reservoir_id), None)
        if reservoir is None:
            reservoir = reservoirs[0]

    if reservoir is None:
        return {
            "has_reservoir": False,
            "reservoir": None,
            "weather": {
                "requested_city": weather_data.get("municipio_solicitado"),
                "requested_state": weather_data.get("uf"),
                "reference_locality": weather_data.get("localidade_referencia"),
                "source_url": weather_data.get("url_fonte"),
                "fetched_at": weather_data.get("coletado_em"),
                "altitude_m": alt_m,
                "coordinates": coords or None,
                "period_summary": weather_data.get("resumo_periodo"),
            },
            "annual_summary": None,
            "monthly_series": [],
            "daily_series": [],
        }

    bw = float(reservoir.base_width_m)
    bl = float(reservoir.base_length_m)
    tw = float(reservoir.top_width_m)
    tl = float(reservoir.top_length_m)
    h_max = float(reservoir.height_m)
    max_area_m2 = reservoir_surface_area_m2(bw, bl, tw, tl, h_max, h_max)
    max_volume_m3 = reservoir_volume_m3_float(bw, bl, tw, tl, h_max, h_max)

    first_day = date.fromisoformat(daily_weather[0]["data"]) if daily_weather else date.today().replace(month=1, day=1)

    # Organiza leituras diárias de nível (última leitura válida de cada data local)
    raw_levels = [r for r in level_readings_by_reservoir.get(reservoir.id, []) if _is_usable_reading(r)]
    raw_levels.sort(key=lambda r: (getattr(r, "observed_at", datetime.min.replace(tzinfo=timezone.utc)), getattr(r, "id", 0)))

    baseline_level: float | None = None
    level_by_day: dict[date, float] = {}
    for row in raw_levels:
        d_local = _to_local_date(row.observed_at)
        if d_local is None or row.level_m is None:
            continue
        lvl = float(row.level_m)
        if d_local < first_day:
            baseline_level = lvl
        else:
            level_by_day[d_local] = lvl

    # Organiza volumes diários de hidrômetros de entrada e saída deste reservatório
    inflow_by_day: dict[date, float] = defaultdict(float)
    outflow_by_day: dict[date, float] = defaultdict(float)
    reservoir_meters = [m for m in hydrometers if m.reservoir_id == reservoir.id and getattr(m, "is_active", True)]
    inlet_count = sum(1 for m in reservoir_meters if m.kind == "entrada")
    outlet_count = sum(1 for m in reservoir_meters if m.kind != "entrada")

    for meter in reservoir_meters:
        target = inflow_by_day if meter.kind == "entrada" else outflow_by_day
        for row in hydrometer_readings_by_meter.get(meter.id, []):
            if not _is_usable_reading(row) or row.volume_m3 is None:
                continue
            d_local = _to_local_date(row.observed_at)
            if d_local is not None and float(row.volume_m3) >= 0:
                target[d_local] += float(row.volume_m3)

    # Monta a série diária combinada (01/01 .. hoje)
    carry_level = baseline_level
    daily_rows: list[dict] = []

    for w_day in daily_weather:
        d_obj = date.fromisoformat(w_day["data"])
        measured_today = d_obj in level_by_day
        if measured_today:
            carry_level = level_by_day[d_obj]

        rates = calculate_daily_evaporation_rates(w_day, latitude_deg=lat_deg, altitude_m=alt_m)
        evap_mm = rates["evap_penman_mm"]
        et0_mm = rates["et0_fao56_mm"]
        rain_mm = float(w_day.get("chuva_mm") or 0.0)

        if carry_level is not None:
            area_m2 = round(reservoir_surface_area_m2(bw, bl, tw, tl, h_max, carry_level), 2)
            vol_m3 = round(reservoir_volume_m3_float(bw, bl, tw, tl, h_max, carry_level), 2)
            evap_m3 = round((evap_mm / 1000.0) * area_m2, 3) if evap_mm is not None else None
            rain_m3 = round((rain_mm / 1000.0) * area_m2, 3)
        else:
            area_m2 = None
            vol_m3 = None
            evap_m3 = None
            rain_m3 = None

        inflow_m3 = round(inflow_by_day.get(d_obj, 0.0), 3) if inlet_count else None
        outflow_m3 = round(outflow_by_day.get(d_obj, 0.0), 3) if outlet_count else None

        daily_rows.append({
            "date": w_day["data"],
            "month": d_obj.month,
            "temp_media_c": w_day.get("temp_media_c"),
            "chuva_mm": rain_mm,
            "umidade_media_pct": w_day.get("umidade_media_pct"),
            "ponto_orvalho_medio_c": w_day.get("ponto_orvalho_medio_c"),
            "vento_medio_kmh": w_day.get("vento_medio_kmh"),
            "pressao_media_hpa": w_day.get("pressao_media_hpa"),
            "radiacao_solar_mj_m2": w_day.get("radiacao_solar_mj_m2"),
            "level_m": round(carry_level, 3) if carry_level is not None else None,
            "level_measured": measured_today,
            "area_m2": area_m2,
            "volume_m3": vol_m3,
            "inflow_m3": inflow_m3,
            "outflow_m3": outflow_m3,
            "rain_m3": rain_m3,
            "evap_penman_mm": round(evap_mm, 2) if evap_mm is not None else None,
            "et0_fao56_mm": round(et0_mm, 2) if et0_mm is not None else None,
            "evap_penman_m3": evap_m3,
        })

    def summarize_slice(rows: list[dict], initial_ref_volume: float | None) -> dict:
        days_count = len(rows)
        evap_mm_vals = [r["evap_penman_mm"] for r in rows if r["evap_penman_mm"] is not None]
        et0_mm_vals = [r["et0_fao56_mm"] for r in rows if r["et0_fao56_mm"] is not None]
        evap_m3_vals = [r["evap_penman_m3"] for r in rows if r["evap_penman_m3"] is not None]
        rain_mm_total = round(sum(r["chuva_mm"] or 0.0 for r in rows), 1)
        rain_m3_vals = [r["rain_m3"] for r in rows if r["rain_m3"] is not None]
        area_vals = [r["area_m2"] for r in rows if r["area_m2"] is not None]
        vol_rows = [r for r in rows if r["volume_m3"] is not None]

        inflow_total = round(sum(r["inflow_m3"] or 0.0 for r in rows), 2) if inlet_count else None
        outflow_total = round(sum(r["outflow_m3"] or 0.0 for r in rows), 2) if outlet_count else None
        rain_m3_total = round(sum(rain_m3_vals), 2) if rain_m3_vals else None
        mean_area = round(sum(area_vals) / len(area_vals), 2) if area_vals else None

        start_vol = initial_ref_volume if initial_ref_volume is not None else (vol_rows[0]["volume_m3"] if vol_rows else None)
        end_vol = vol_rows[-1]["volume_m3"] if vol_rows else None
        delta_vol = round(end_vol - start_vol, 2) if (start_vol is not None and end_vol is not None) else None

        balance_m3 = None
        balance_mm_day = None
        if None not in (inflow_total, outflow_total, rain_m3_total, delta_vol):
            balance_m3 = round(inflow_total + rain_m3_total - outflow_total - delta_vol, 2)
            if mean_area and mean_area > 0 and days_count > 0:
                balance_mm_day = round((1000.0 * balance_m3) / (mean_area * days_count), 2)

        return {
            "period_start": rows[0]["date"] if rows else None,
            "period_end": rows[-1]["date"] if rows else None,
            "days_count": days_count,
            "mean_area_m2": mean_area,
            "current_level_m": vol_rows[-1]["level_m"] if vol_rows else None,
            "current_area_m2": vol_rows[-1]["area_m2"] if vol_rows else None,
            "current_volume_m3": end_vol,
            "evap_penman_total_m3": round(sum(evap_m3_vals), 2) if evap_m3_vals else None,
            "evap_penman_total_mm": round(sum(evap_mm_vals), 2) if evap_mm_vals else None,
            "evap_penman_mean_mm_day": round(sum(evap_mm_vals) / len(evap_mm_vals), 2) if evap_mm_vals else None,
            "et0_fao56_mean_mm_day": round(sum(et0_mm_vals) / len(et0_mm_vals), 2) if et0_mm_vals else None,
            "rain_total_mm": rain_mm_total,
            "rain_total_m3": rain_m3_total,
            "inflow_total_m3": inflow_total,
            "outflow_total_m3": outflow_total,
            "initial_volume_m3": round(start_vol, 2) if start_vol is not None else None,
            "final_volume_m3": round(end_vol, 2) if end_vol is not None else None,
            "delta_volume_m3": delta_vol,
            "balance_residual_m3": balance_m3,
            "balance_residual_mm_day": balance_mm_day,
        }

    baseline_vol = (
        reservoir_volume_m3_float(bw, bl, tw, tl, h_max, baseline_level)
        if baseline_level is not None
        else None
    )

    by_month: dict[int, list[dict]] = defaultdict(list)
    for row in daily_rows:
        by_month[row["month"]].append(row)

    monthly_series: list[dict] = []
    prev_end_vol = baseline_vol
    for m in sorted(by_month):
        m_rows = by_month[m]
        summary_m = summarize_slice(m_rows, prev_end_vol)
        summary_m["month"] = m
        monthly_series.append(summary_m)
        if summary_m["final_volume_m3"] is not None:
            prev_end_vol = summary_m["final_volume_m3"]

    annual_summary = summarize_slice(daily_rows, baseline_vol)

    return {
        "has_reservoir": True,
        "reservoir": {
            "id": reservoir.id,
            "name": reservoir.name,
            "base_width_m": bw,
            "base_length_m": bl,
            "top_width_m": tw,
            "top_length_m": tl,
            "height_m": h_max,
            "max_surface_area_m2": round(max_area_m2, 2),
            "max_volume_m3": round(max_volume_m3, 2),
            "inlet_meters_count": inlet_count,
            "outlet_meters_count": outlet_count,
        },
        "available_reservoirs": [{"id": r.id, "name": r.name} for r in reservoirs],
        "weather": {
            "requested_city": weather_data.get("municipio_solicitado"),
            "requested_state": weather_data.get("uf"),
            "reference_locality": weather_data.get("localidade_referencia"),
            "source_url": weather_data.get("url_fonte"),
            "fetched_at": weather_data.get("coletado_em"),
            "altitude_m": alt_m,
            "coordinates": coords or None,
            "period_summary": weather_data.get("resumo_periodo"),
        },
        "annual_summary": annual_summary,
        "monthly_series": monthly_series,
        "daily_series": daily_rows,
    }


class LiveMeteorologyJobManager:
    """Gerencia execuções voláteis em background do scraping meteorológico (sem persistência em BD).

    Cada abertura da tela inicia uma execução real do scraper em thread separada,
    permitindo que a UI consulte o progresso (estação localizada e lotes concluídos)
    sem congelar a aplicação. Jobs finalizados expiram da memória após o consumo/TTL.
    """

    def __init__(self, max_workers: int = 2, ttl_seconds: float = 120.0) -> None:
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="triton-meteo-scrape")
        self._lock = threading.Lock()
        self._jobs: dict[str, dict] = {}
        self._running_by_key: dict[tuple[int, str], str] = {}
        self._ttl_seconds = ttl_seconds

    def _cleanup_locked(self) -> None:
        now_ts = time.monotonic()
        expired = [
            jid for jid, job in self._jobs.items()
            if job["status"] in {"ready", "failed"} and (now_ts - job["finished_monotonic"]) > self._ttl_seconds
        ]
        for jid in expired:
            self._jobs.pop(jid, None)

    def start_job(
        self,
        *,
        property_id: int,
        scope: str,
        city: str,
        state: str,
        start_date: str,
        end_date: str,
        fallback_latitude: float | None = None,
        scraper_fn: Callable | None = None,
    ) -> dict:
        """Inicia uma nova execução ao vivo (reaproveita apenas se já houver uma idêntica em andamento)."""
        run_scraper = scraper_fn or coletar_historico_meteorologico
        key = (property_id, scope)

        with self._lock:
            self._cleanup_locked()
            running_id = self._running_by_key.get(key)
            if running_id and running_id in self._jobs and self._jobs[running_id]["status"] == "scraping":
                return self._public_view(self._jobs[running_id])

            job_id = uuid4().hex
            job = {
                "job_id": job_id,
                "property_id": property_id,
                "scope": scope,
                "status": "scraping",
                "started_monotonic": time.monotonic(),
                "finished_monotonic": 0.0,
                "progress": {
                    "stage": "locating_station",
                    "requested_city": city,
                    "requested_state": state,
                    "period_start": start_date,
                    "period_end": end_date,
                    "localidade_referencia": None,
                    "url_fonte": None,
                    "completed_blocks": 0,
                    "total_blocks": None,
                },
                "result": None,
                "error": None,
            }
            self._jobs[job_id] = job
            self._running_by_key[key] = job_id

        def on_progress(update: dict) -> None:
            with self._lock:
                if job_id in self._jobs:
                    self._jobs[job_id]["progress"].update(update)

        def worker() -> None:
            try:
                data = run_scraper(
                    municipio=city,
                    uf=state,
                    data_inicio=start_date,
                    data_fim=end_date,
                    concorrencia=4,
                    fallback_latitude=fallback_latitude,
                    on_progress=on_progress,
                )
                with self._lock:
                    if job_id in self._jobs:
                        self._jobs[job_id]["status"] = "ready"
                        self._jobs[job_id]["result"] = data
                        self._jobs[job_id]["finished_monotonic"] = time.monotonic()
                    if self._running_by_key.get(key) == job_id:
                        self._running_by_key.pop(key, None)
            except Exception as exc:
                with self._lock:
                    if job_id in self._jobs:
                        self._jobs[job_id]["status"] = "failed"
                        self._jobs[job_id]["error"] = str(exc) or "Falha ao coletar dados meteorológicos."
                        self._jobs[job_id]["finished_monotonic"] = time.monotonic()
                    if self._running_by_key.get(key) == job_id:
                        self._running_by_key.pop(key, None)

        self._executor.submit(worker)
        with self._lock:
            return self._public_view(self._jobs[job_id])

    def get_job(self, property_id: int, job_id: str, *, consume: bool = False) -> dict | None:
        with self._lock:
            self._cleanup_locked()
            job = self._jobs.get(job_id)
            if job is None or job["property_id"] != property_id:
                return None
            snapshot = dict(job)
            snapshot["progress"] = dict(job["progress"])
            snapshot["elapsed_seconds"] = round(
                ((job["finished_monotonic"] or time.monotonic()) - job["started_monotonic"]), 1
            )
            if consume and job["status"] in {"ready", "failed"}:
                self._jobs.pop(job_id, None)
            return snapshot

    @staticmethod
    def _public_view(job: dict) -> dict:
        return {
            "job_id": job["job_id"],
            "property_id": job["property_id"],
            "scope": job["scope"],
            "status": job["status"],
            "progress": dict(job["progress"]),
            "elapsed_seconds": round(
                ((job["finished_monotonic"] or time.monotonic()) - job["started_monotonic"]), 1
            ),
            "error": job["error"],
        }


live_meteorology_jobs = LiveMeteorologyJobManager()
