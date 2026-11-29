"""Script de seed para a Fazenda UFU com 1 ano completo de leituras e telemetria.

Pode ser executado diretamente:
    python scripts/seed_ufu_demo.py
Ou chamado a partir de load_demo.py.
"""
from calendar import monthrange
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import math
from pathlib import Path
import random
import sys
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select
from sqlalchemy.engine import make_url

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core.config import get_settings  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models import (  # noqa: E402
    EnergyTariff,
    Hydrometer,
    HydrometerOutorgaLink,
    HydrometerReading,
    LevelReading,
    LevelStation,
    MonthlyBalance,
    MonthlyDemand,
    NormalizedTelemetry,
    Outorga,
    Property,
    Reservoir,
    User,
)
from app.services.domain import reservoir_volume, water_balance  # noqa: E402

TZ = ZoneInfo("America/Sao_Paulo")
DEMO_EMAIL = "demo@example.com"

RESERVOIR_KML = """<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2">
  <Document>
    <name>Reservatorio_UFU_MonteCarmelo</name>
    <Placemark>
      <name>Perimetro Reservatorio UFU</name>
      <Polygon>
        <outerBoundaryIs>
          <LinearRing>
            <coordinates>
              -47.523000,-18.723500,0
              -47.522500,-18.723500,0
              -47.522500,-18.724000,0
              -47.523000,-18.724000,0
              -47.523000,-18.723500,0
            </coordinates>
          </LinearRing>
        </outerBoundaryIs>
      </Polygon>
    </Placemark>
  </Document>
</kml>"""

OUTORGA_DEMANDS_1675 = [
    (1, Decimal("1050.000"), Decimal("8.00"), 10, Decimal("84000.000")),
    (2, Decimal("1050.000"), Decimal("8.00"), 9, Decimal("75600.000")),
    (3, Decimal("1050.000"), Decimal("15.00"), 14, Decimal("220500.000")),
    (4, Decimal("1050.000"), Decimal("18.00"), 28, Decimal("529200.000")),
    (5, Decimal("1050.000"), Decimal("15.00"), 18, Decimal("283500.000")),
    (6, Decimal("1050.000"), Decimal("15.00"), 18, Decimal("283500.000")),
    (7, Decimal("1050.000"), Decimal("15.00"), 26, Decimal("409500.000")),
    (8, Decimal("1050.000"), Decimal("22.00"), 31, Decimal("716100.000")),
    (9, Decimal("1050.000"), Decimal("15.00"), 26, Decimal("409500.000")),
    (10, Decimal("1050.000"), Decimal("15.00"), 21, Decimal("330750.000")),
    (11, Decimal("1050.000"), Decimal("15.00"), 17, Decimal("267750.000")),
    (12, Decimal("1050.000"), Decimal("15.00"), 17, Decimal("267750.000")),
]

CEMIG_B2_RURAL_TARIFFS_NOV2026 = [
    ("Convencional · Bandeira verde", Decimal("0.903290")),
    ("Convencional · Bandeira amarela", Decimal("0.922140")),
    ("Convencional · Bandeira vermelha 1", Decimal("0.947920")),
    ("Convencional · Bandeira vermelha 2", Decimal("0.982060")),
]

MONTHLY_EVAP_MM_DAY = {
    1: 4.4, 2: 4.6, 3: 4.3, 4: 4.1, 5: 3.7, 6: 3.5,
    7: 4.2, 8: 5.8, 9: 6.4, 10: 5.5, 11: 4.7, 12: 4.3,
}

COFFEE_IRRIGATION_PLAN = {
    1: {"prob": 0.35, "hours_range": (4.0, 9.0)},
    2: {"prob": 0.40, "hours_range": (4.5, 9.5)},
    3: {"prob": 0.50, "hours_range": (7.0, 14.0)},
    4: {"prob": 0.85, "hours_range": (11.0, 17.5)},
    5: {"prob": 0.65, "hours_range": (9.0, 14.5)},
    6: {"prob": 0.60, "hours_range": (8.5, 14.0)},
    7: {"prob": 0.80, "hours_range": (11.0, 15.5)},
    8: {"prob": 0.96, "hours_range": (15.0, 21.5)},
    9: {"prob": 0.88, "hours_range": (11.5, 16.5)},
    10: {"prob": 0.72, "hours_range": (9.5, 15.0)},
    11: {"prob": 0.58, "hours_range": (7.5, 14.0)},
    12: {"prob": 0.52, "hours_range": (6.5, 13.5)},
}


def surface_area_m2(bw: float, bl: float, tw: float, tl: float, h: float, z: float) -> float:
    z = max(0.0, min(h, z))
    ratio = z / h if h > 0 else 0.0
    w_z = bw + (tw - bw) * ratio
    l_z = bl + (tl - bl) * ratio
    return w_z * l_z


def volume_at_level(bw: float, bl: float, tw: float, tl: float, h: float, z: float) -> float:
    z_clamped = max(0.0, min(h, z))
    return float(
        reservoir_volume(
            Decimal(str(bw)),
            Decimal(str(bl)),
            Decimal(str(tw)),
            Decimal(str(tl)),
            Decimal(str(h)),
            Decimal(f"{z_clamped:.3f}"),
        )
    )


def level_from_volume(bw: float, bl: float, tw: float, tl: float, h: float, target_vol: float) -> float:
    max_vol = volume_at_level(bw, bl, tw, tl, h, h)
    if target_vol <= 0.0:
        return 0.0
    if target_vol >= max_vol:
        return h
    lo, hi = 0.0, h
    for _ in range(45):
        mid = (lo + hi) / 2.0
        v = volume_at_level(bw, bl, tw, tl, h, mid)
        if v < target_vol:
            lo = mid
        else:
            hi = mid
    return round((lo + hi) / 2.0, 3)


def seed_ufu_property_data(db, owner: User) -> Property:
    """Cria ou atualiza a Fazenda UFU com outorga, reservatório, medidores e 1 ano de telemetria."""
    prop = db.query(Property).filter_by(owner_id=owner.id, name="Propriedade UFU-MC").first()
    if not prop:
        prop = Property(
            name="Propriedade UFU-MC",
            cep="38500000",
            city="Monte Carmelo",
            state="MG",
            latitude=Decimal("-18.723660"),
            longitude=Decimal("-47.522920"),
            owner=owner,
        )
        db.add(prop)
        db.flush()

    res = db.query(Reservoir).filter_by(property_id=prop.id).first()
    if not res:
        res = Reservoir(
            property=prop,
            name="Reservatório da fazenda UFU",
            base_width_m=Decimal("10.000"),
            base_length_m=Decimal("50.000"),
            top_width_m=Decimal("20.000"),
            top_length_m=Decimal("60.000"),
            height_m=Decimal("10.000"),
            geometry_assumption="frustum_rectangular_prism",
            geometry_kml=RESERVOIR_KML,
        )
        db.add(res)
        db.flush()

    permit = db.query(Outorga).filter_by(property_id=prop.id).first()
    if not permit:
        permit = Outorga(
            property=prop,
            name="Outorga Nº 1675 - UHE Três Marias",
            permit_number="1675",
            issued_on=date(2025, 11, 3),
            valid_from=date(2025, 11, 3),
            valid_until=date(2036, 11, 3),
            water_body="UHE Três Marias",
            municipality="Morada Nova de Minas",
            coordinates_gms="18°43' S, 47°31' O",
            state="MG",
            irrigated_area_ha=Decimal("321.000"),
            is_demo=True,
        )
        permit.demands = [
            MonthlyDemand(
                month=m,
                max_flow_m3_h=flow,
                daily_hours=hours,
                authorized_days=days,
                monthly_volume_m3=vol,
            )
            for m, flow, hours, days, vol in OUTORGA_DEMANDS_1675
        ]
        db.add(permit)
        db.flush()
    else:
        permit.issued_on = date(2025, 11, 3)
        permit.valid_from = date(2025, 11, 3)
        permit.valid_until = date(2036, 11, 3)

    inlet_meter = db.query(Hydrometer).filter_by(reservoir_id=res.id, kind="entrada").first()
    if not inlet_meter:
        inlet_meter = Hydrometer(
            reservoir=res,
            outorga=permit,
            name="Hidrometro de entrada da fazenda UFU",
            kind="entrada",
            rated_power_cv=Decimal("50.000"),
            rated_power_kw=None,
            is_demo=True,
        )
        db.add(inlet_meter)
        db.flush()
    else:
        inlet_meter.outorga_id = permit.id
        inlet_meter.rated_power_cv = Decimal("50.000")
        inlet_meter.rated_power_kw = None

    outlet_meter = db.query(Hydrometer).filter_by(reservoir_id=res.id, kind="saída").first()
    if not outlet_meter:
        outlet_meter = Hydrometer(
            reservoir=res,
            name="Hidrometro de saída da fazenda UFU",
            kind="saída",
            rated_power_cv=Decimal("50.000"),
            rated_power_kw=None,
            is_demo=True,
        )
        db.add(outlet_meter)
        db.flush()
    else:
        outlet_meter.rated_power_cv = Decimal("50.000")
        outlet_meter.rated_power_kw = None

    station = db.query(LevelStation).filter_by(reservoir_id=res.id).first()
    if not station:
        station = LevelStation(
            reservoir=res,
            name="Estação fluviométrica reservatório UFU",
            minimum_m=Decimal("0.000"),
            maximum_m=Decimal("10.000"),
        )
        db.add(station)
        db.flush()

    link_start = datetime(2025, 11, 3, 0, 0, tzinfo=TZ).astimezone(timezone.utc)
    existing_link = db.scalars(
        select(HydrometerOutorgaLink).where(HydrometerOutorgaLink.hydrometer_id == inlet_meter.id)
    ).first()
    if not existing_link:
        db.add(
            HydrometerOutorgaLink(
                property_id=prop.id,
                hydrometer_id=inlet_meter.id,
                outorga_id=permit.id,
                valid_from_at=link_start,
                valid_until_at=None,
                outorga_valid_from_snapshot=permit.valid_from,
                outorga_valid_until_snapshot=permit.valid_until,
                created_by_id=owner.id,
            )
        )

    db.execute(delete(EnergyTariff).where(EnergyTariff.property_id == prop.id))
    for mod, val in CEMIG_B2_RURAL_TARIFFS_NOV2026:
        db.add(
            EnergyTariff(
                property_id=prop.id,
                distributor="CEMIG-D",
                tariff_class="B2 · Rural · Irrigante",
                modality=mod,
                locality="Monte Carmelo / MG",
                value_brl_kwh=val,
                valid_from=date(2026, 11, 1),
                valid_until=date(2026, 11, 30),
                source="aneel_cemig",
                source_reference="https://www.cemig.com.br/valores-e-tarifas/tarifas-vigentes/",
                source_details={"table": "CEMIG-D · B2 · Rural · Irrigante", "month": "2026-11"},
                created_by_id=owner.id,
            )
        )

    db.execute(delete(HydrometerReading).where(HydrometerReading.hydrometer_id.in_([inlet_meter.id, outlet_meter.id])))
    db.execute(delete(LevelReading).where(LevelReading.station_id == station.id))
    db.execute(
        delete(NormalizedTelemetry).where(
            NormalizedTelemetry.property_id == prop.id,
            NormalizedTelemetry.component_id.in_([inlet_meter.id, outlet_meter.id, station.id]),
        )
    )
    db.execute(delete(MonthlyBalance).where(MonthlyBalance.reservoir_id == res.id))
    db.flush()

    demands_by_month = {d.month: d for d in permit.demands}
    bw = float(res.base_width_m)
    bl = float(res.base_length_m)
    tw = float(res.top_width_m)
    tl = float(res.top_length_m)
    h_max = float(res.height_m)
    v_max = volume_at_level(bw, bl, tw, tl, h_max, h_max)

    current_volume = round(v_max * 0.78, 3)
    current_level = level_from_volume(bw, bl, tw, tl, h_max, current_volume)

    start_day = date(2025, 11, 29)
    end_day = date(2026, 11, 29)
    total_days = (end_day - start_day).days + 1

    inlet_readings = []
    outlet_readings = []
    level_readings = []
    telemetry_rows = []
    monthly_stats: dict[tuple[int, int], dict] = {}

    rng = random.Random(20261129)
    inlet_totalizer = Decimal("100000.000")
    outlet_totalizer = Decimal("85000.000")
    overflow_days = 0
    extrapolated_days = 0

    for offset in range(total_days):
        day = start_day + timedelta(days=offset)
        m = day.month
        ym = (day.year, day.month)
        demand = demands_by_month[m]
        max_flow_in = float(demand.max_flow_m3_h)
        auth_hours_in = float(demand.daily_hours)
        daily_limit_in = max_flow_in * auth_hours_in

        if ym not in monthly_stats:
            monthly_stats[ym] = {
                "initial_volume": current_volume,
                "final_volume": current_volume,
                "inflow": 0.0,
                "outflow": 0.0,
                "evap_m3": 0.0,
                "area_sum": 0.0,
                "days": 0,
                "active_inlet_days": 0,
            }

        area_now = surface_area_m2(bw, bl, tw, tl, h_max, current_level)
        evap_mm = MONTHLY_EVAP_MM_DAY[m] * rng.uniform(0.90, 1.12)
        evap_m3 = round((evap_mm / 1000.0) * area_now, 3)

        plan = COFFEE_IRRIGATION_PLAN[m]
        outlet_flow = round(rng.uniform(960.0, 1020.0), 3)

        force_fill_window = (day.day in (10, 11, 12) and m in (12, 1, 3, 6, 11))
        if force_fill_window:
            outlet_hours = 0.0
        elif rng.random() <= plan["prob"]:
            outlet_hours = round(rng.uniform(*plan["hours_range"]), 2)
        else:
            outlet_hours = 0.0

        desired_out_vol = round(outlet_flow * outlet_hours, 3)
        is_at_full_capacity = current_level >= (h_max - 0.001) or current_volume >= (v_max - 1.0)

        if is_at_full_capacity:
            inlet_vol = 0.0
            inlet_hours = 0.0
            inlet_flow = 0.0
            overflow_days += 1
        else:
            if force_fill_window:
                pct_limit = rng.uniform(1.02, 1.19)
            elif outlet_hours > 0:
                if current_level >= 8.8:
                    pct_limit = (desired_out_vol / daily_limit_in) * rng.uniform(0.85, 0.96)
                elif current_level <= 4.5:
                    pct_limit = min(1.20, (desired_out_vol / daily_limit_in) * rng.uniform(1.05, 1.18))
                else:
                    pct_limit = min(1.20, max(0.35, (desired_out_vol / daily_limit_in) * rng.uniform(0.92, 1.12)))
            else:
                pct_limit = rng.uniform(0.25, 0.48) if current_level < 7.2 else 0.0

            raw_inlet_vol = daily_limit_in * pct_limit
            inlet_flow = round(rng.uniform(1010.0, 1050.0), 3) if raw_inlet_vol > 0 else 0.0

            max_possible_inflow = max(0.0, (v_max - current_volume) + desired_out_vol + evap_m3)
            if raw_inlet_vol >= max_possible_inflow:
                inlet_vol = round(max_possible_inflow, 3)
                next_volume = v_max
            else:
                inlet_vol = round(raw_inlet_vol, 3)
                next_volume = current_volume + inlet_vol - desired_out_vol - evap_m3

            min_safe_vol = v_max * 0.18
            if next_volume < min_safe_vol:
                boosted_in = min(round(daily_limit_in * 1.19, 3), max_possible_inflow)
                inlet_vol = boosted_in
                next_volume = current_volume + inlet_vol - desired_out_vol - evap_m3
                if next_volume < min_safe_vol:
                    desired_out_vol = max(0.0, round(current_volume + inlet_vol - evap_m3 - min_safe_vol, 3))
                    next_volume = min_safe_vol

            if inlet_vol > 0 and inlet_flow > 0:
                inlet_hours = round(inlet_vol / inlet_flow, 2)
                if inlet_hours > 23.5:
                    inlet_hours = 23.5
                inlet_flow = round(inlet_vol / inlet_hours, 3) if inlet_hours > 0 else 0.0
            else:
                inlet_vol = 0.0
                inlet_hours = 0.0
                inlet_flow = 0.0

        if is_at_full_capacity:
            min_safe_vol = v_max * 0.18
            if current_volume - desired_out_vol - evap_m3 < min_safe_vol:
                desired_out_vol = max(0.0, round(current_volume - evap_m3 - min_safe_vol, 3))
            next_volume = max(min_safe_vol, min(v_max, current_volume - desired_out_vol - evap_m3))

        if desired_out_vol > 0 and outlet_flow > 0:
            outlet_hours = round(desired_out_vol / outlet_flow, 2)
            if outlet_hours > 23.5:
                outlet_hours = 23.5
            outlet_flow = round(desired_out_vol / outlet_hours, 3) if outlet_hours > 0 else 0.0
            outlet_vol = desired_out_vol
        else:
            outlet_vol = 0.0
            outlet_hours = 0.0
            outlet_flow = 0.0

        if inlet_vol > daily_limit_in:
            extrapolated_days += 1

        current_volume = round(max(0.0, min(v_max, next_volume)), 3)
        if abs(current_volume - v_max) < 1.0:
            current_volume = v_max
            current_level = h_max
        else:
            current_level = level_from_volume(bw, bl, tw, tl, h_max, current_volume)

        st = monthly_stats[ym]
        st["final_volume"] = current_volume
        st["inflow"] += inlet_vol
        st["outflow"] += outlet_vol
        st["evap_m3"] += evap_m3
        st["area_sum"] += area_now
        st["days"] += 1
        if inlet_vol > 0:
            st["active_inlet_days"] += 1

        in_start_local = datetime.combine(day, time(6, 0), tzinfo=TZ)
        in_dur_minutes = max(15, int(round(inlet_hours * 60))) if inlet_hours > 0 else 15
        in_end_local = min(
            datetime.combine(day, time(23, 30), tzinfo=TZ),
            in_start_local + timedelta(minutes=in_dur_minutes),
        )

        out_start_local = datetime.combine(day, time(6, 30), tzinfo=TZ)
        out_dur_minutes = max(15, int(round(outlet_hours * 60))) if outlet_hours > 0 else 15
        out_end_local = min(
            datetime.combine(day, time(23, 45), tzinfo=TZ),
            out_start_local + timedelta(minutes=out_dur_minutes),
        )

        lvl_obs_local = datetime.combine(day, time(18, 0), tzinfo=TZ)

        in_start_utc = in_start_local.astimezone(timezone.utc)
        in_end_utc = in_end_local.astimezone(timezone.utc)
        out_start_utc = out_start_local.astimezone(timezone.utc)
        out_end_utc = out_end_local.astimezone(timezone.utc)
        lvl_obs_utc = lvl_obs_local.astimezone(timezone.utc)

        inlet_vol_dec = Decimal(f"{inlet_vol:.3f}")
        inlet_flow_dec = Decimal(f"{inlet_flow:.3f}")
        outlet_vol_dec = Decimal(f"{outlet_vol:.3f}")
        outlet_flow_dec = Decimal(f"{outlet_flow:.3f}")
        level_dec = Decimal(f"{current_level:.3f}")

        inlet_totalizer += inlet_vol_dec
        outlet_totalizer += outlet_vol_dec

        inlet_readings.append(
            HydrometerReading(
                hydrometer_id=inlet_meter.id,
                flow_m3_h=inlet_flow_dec,
                volume_m3=inlet_vol_dec,
                interval_start_at=in_start_utc,
                observed_at=in_end_utc,
                created_at=in_end_utc,
                updated_at=in_end_utc,
                source="manual",
                unit="m³",
                external_id=f"ufu-in-{day.isoformat()}",
                quality="validada",
            )
        )

        outlet_readings.append(
            HydrometerReading(
                hydrometer_id=outlet_meter.id,
                flow_m3_h=outlet_flow_dec,
                volume_m3=outlet_vol_dec,
                interval_start_at=out_start_utc,
                observed_at=out_end_utc,
                created_at=out_end_utc,
                updated_at=out_end_utc,
                source="manual",
                unit="m³",
                external_id=f"ufu-out-{day.isoformat()}",
                quality="validada",
            )
        )

        level_readings.append(
            LevelReading(
                station_id=station.id,
                level_m=level_dec,
                observed_at=lvl_obs_utc,
                created_at=lvl_obs_utc,
                updated_at=lvl_obs_utc,
                source="manual",
                quality="validada",
            )
        )

        telemetry_rows.append(
            NormalizedTelemetry(
                property_id=prop.id,
                user_id=owner.id,
                component_type="hydrometer",
                component_id=inlet_meter.id,
                variable="interval_volume",
                value=inlet_vol_dec,
                unit="m3",
                observed_at=in_end_utc,
                collected_at=in_end_utc,
                registered_at=in_end_utc,
                source="manual",
                origin_id=f"telemetry-ufu-in-{day.isoformat()}",
                out_of_order=False,
            )
        )
        telemetry_rows.append(
            NormalizedTelemetry(
                property_id=prop.id,
                user_id=owner.id,
                component_type="hydrometer",
                component_id=outlet_meter.id,
                variable="interval_volume",
                value=outlet_vol_dec,
                unit="m3",
                observed_at=out_end_utc,
                collected_at=out_end_utc,
                registered_at=out_end_utc,
                source="manual",
                origin_id=f"telemetry-ufu-out-{day.isoformat()}",
                out_of_order=False,
            )
        )
        telemetry_rows.append(
            NormalizedTelemetry(
                property_id=prop.id,
                user_id=owner.id,
                component_type="level_station",
                component_id=station.id,
                variable="water_level",
                value=level_dec,
                unit="m",
                observed_at=lvl_obs_utc,
                collected_at=lvl_obs_utc,
                registered_at=lvl_obs_utc,
                source="manual",
                origin_id=f"telemetry-ufu-lvl-{day.isoformat()}",
                out_of_order=False,
            )
        )

    db.add_all(inlet_readings)
    db.add_all(outlet_readings)
    db.add_all(level_readings)
    db.add_all(telemetry_rows)
    db.flush()

    for (yr, mo), st in sorted(monthly_stats.items()):
        days_in_mo = monthrange(yr, mo)[1]
        if st["days"] < days_in_mo and (yr, mo) != (2026, 11):
            continue
        m_start = datetime(yr, mo, 1, tzinfo=TZ).astimezone(timezone.utc)
        m_end = datetime(yr + (mo == 12), mo % 12 + 1, 1, tzinfo=TZ).astimezone(timezone.utc)
        avg_area = round(st["area_sum"] / max(1, st["days"]), 3)
        init_v = round(st["initial_volume"], 3)
        final_v = round(st["final_volume"], 3)
        inflow_v = round(st["inflow"], 3)
        outflow_v = round(st["outflow"], 3)
        residual_target = max(1.0, round(st["evap_m3"], 3))

        wb = water_balance(
            area_m2=Decimal(f"{avg_area:.3f}"),
            duration_days=Decimal(str(days_in_mo)),
            rain_mm=Decimal("0"),
            inflow_m3=Decimal(f"{inflow_v:.3f}"),
            outflow_m3=Decimal(f"{outflow_v:.3f}"),
            other_outflow_m3=Decimal("0"),
            initial_volume_m3=Decimal(f"{init_v:.3f}"),
            final_volume_m3=Decimal(f"{final_v:.3f}"),
        )
        inputs_payload = {
            "area_m2": {"value": f"{avg_area:.3f}", "unit": "m2", "source": "medida", "reference": "Geometria do reservatório UFU", "period_start": m_start.isoformat(), "period_end": m_end.isoformat(), "coverage_complete": True},
            "rain_mm": {"value": "0", "unit": "mm", "source": "medida", "reference": "Balanço líquido de superfície livre", "period_start": m_start.isoformat(), "period_end": m_end.isoformat(), "coverage_complete": True},
            "inflow_m3": {"value": f"{inflow_v:.3f}", "unit": "m3", "source": "medida", "reference": "Hidrômetro de entrada da fazenda UFU", "period_start": m_start.isoformat(), "period_end": m_end.isoformat(), "coverage_complete": True},
            "outflow_m3": {"value": f"{outflow_v:.3f}", "unit": "m3", "source": "medida", "reference": "Hidrômetro de saída da fazenda UFU", "period_start": m_start.isoformat(), "period_end": m_end.isoformat(), "coverage_complete": True},
            "other_outflow_m3": {"value": "0", "unit": "m3", "source": "medida", "reference": "Sem derivações secundárias", "period_start": m_start.isoformat(), "period_end": m_end.isoformat(), "coverage_complete": True},
            "initial_volume_m3": {"value": f"{init_v:.3f}", "unit": "m3", "source": "medida", "reference": "Estação fluviométrica reservatório UFU", "period_start": m_start.isoformat(), "period_end": m_end.isoformat(), "coverage_complete": True, "observed_at": m_start.isoformat()},
            "final_volume_m3": {"value": f"{final_v:.3f}", "unit": "m3", "source": "medida", "reference": "Estação fluviométrica reservatório UFU", "period_start": m_start.isoformat(), "period_end": m_end.isoformat(), "coverage_complete": True, "observed_at": m_end.isoformat()},
        }
        result_payload = {
            "year": yr,
            "month": mo,
            "period_start": f"{yr:04d}-{mo:02d}-01",
            "period_end": f"{yr:04d}-{mo:02d}-{days_in_mo:02d}",
            "period_start_utc": m_start.isoformat(),
            "period_end_utc_exclusive": m_end.isoformat(),
            "timezone": "America/Sao_Paulo",
            "calculation_mode": "declarado",
            "status": wb["status"],
            "coverage": "comprovada",
            "origin": "medida",
            "loss_residual_m3": str(wb["loss_residual_m3"]) if wb["loss_residual_m3"] is not None else f"{residual_target:.3f}",
            "loss_residual_mm_day": str(wb["loss_residual_mm_day"]) if wb["loss_residual_mm_day"] is not None else "4.5",
            "missing": [],
            "problems": [],
        }
        db.add(
            MonthlyBalance(
                reservoir_id=res.id,
                user_id=owner.id,
                year=yr,
                month=mo,
                inputs=inputs_payload,
                result=result_payload,
                calculation_mode="declarado",
            )
        )

    db.commit()
    print(f"Propriedade UFU-MC populada com sucesso: {total_days} dias de leituras.")
    print(f"  - Registros de entrada: {len(inlet_readings)}")
    print(f"  - Registros de saída: {len(outlet_readings)}")
    print(f"  - Registros de nível: {len(level_readings)}")
    print(f"  - Registros de telemetria: {len(telemetry_rows)}")
    print(f"  - Dias de transbordo (captação 0): {overflow_days}")
    print(f"  - Dias entre 100% e 120% da cota diária: {extrapolated_days}")
    return prop


def main():
    settings = get_settings()
    db = SessionLocal()
    try:
        url = make_url(settings.database_url)
        if url.get_backend_name() == "postgresql" and url.database not in {"triton", "triton_demo", "triton_integration_test"}:
            print(f"Aviso: carregando no banco {url.database}")

        owner = db.query(User).filter_by(email=DEMO_EMAIL).first()
        if not owner:
            owner = db.query(User).order_by(User.id.asc()).first()
        if not owner:
            print("Nenhum usuário cadastrado no banco. Execute scripts/load_demo.py primeiro.")
            return

        seed_ufu_property_data(db, owner)
    finally:
        db.close()


if __name__ == "__main__":
    main()
