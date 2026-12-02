"""Export a sanitized, read-only hydric-use diagnostic from an isolated local copy."""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy import create_engine

from app.main import readings_for_outorga_period
from app.models import MonthlyDemand, Outorga, Property
from app.services.domain import compare_month

TZ = ZoneInfo("America/Sao_Paulo")
ALLOWED_DATABASES = {"triton_demo", "triton_integration_test"}


def serializable(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def sanitize_packet(output: dict) -> dict:
    """Replace database identifiers with packet-local references and strip external IDs."""
    maps = {kind: {} for kind in ("property", "outorga", "meter", "reading", "link")}

    def ref(kind, value):
        if value is None:
            return None
        key = str(value)
        if key not in maps[kind]:
            maps[kind][key] = f"{kind[0].upper()}{len(maps[kind]) + 1:03d}"
        return maps[kind][key]

    packet = dict(output)
    packet.pop("property_id", None)
    packet.pop("outorga_id", None)
    packet["scope"] = {**packet.pop("scope", {}),
        "property_ref": ref("property", output.get("property_id")),
        "outorga_ref": ref("outorga", output.get("outorga_id"))}

    sanitized_intervals = []
    for original in output.get("intervals", []):
        row = dict(original)
        row["reading_ref"] = ref("reading", row.pop("reading_id", None))
        row["meter_ref"] = ref("meter", row.pop("hydrometer_id", None))
        row["outorga_link_ref"] = ref("link", row.pop("outorga_link_id", None))
        row.pop("resolved_outorga_id", None)
        row.pop("external_id", None)
        sanitized_intervals.append(row)
    packet["intervals"] = sanitized_intervals

    sanitized_reviews = []
    for original in output.get("review_items", []):
        row = dict(original)
        row["reading_ref"] = ref("reading", row.pop("reading_id", None))
        row["meter_ref"] = ref("meter", row.pop("hydrometer_id", None))
        row["outorga_link_ref"] = ref("link", row.pop("outorga_link_id", None))
        row.pop("external_id", None)
        sanitized_reviews.append(row)
    packet["review_items"] = sanitized_reviews
    packet["counts"] = {**packet.get("counts", {}),
        "monthly_included_intervals": len(sanitized_intervals), "review_items": len(sanitized_reviews),
        "daily_assigned_intervals": sum(1 for row in sanitized_intervals if row.get("daily_assignment"))}
    packet["view_totals"] = {
        "monthly_m3": packet.get("summary", {}).get("measured_volume_m3"),
        "daily_assigned_m3": packet.get("summary", {}).get("daily_assigned_volume_m3"),
        "weekly_assigned_m3": str(sum((Decimal(row["volume_m3"]) for row in packet.get("weekly_series", [])
                                        if row.get("volume_m3") is not None), Decimal(0))),
        "cross_day_unassigned_m3": packet.get("summary", {}).get("unassigned_cross_day_volume_m3"),
        "weekly_equals_daily_assigned": sum((Decimal(row["volume_m3"]) for row in packet.get("weekly_series", [])
                                              if row.get("volume_m3") is not None), Decimal(0))
            == Decimal(packet.get("summary", {}).get("daily_assigned_volume_m3") or 0),
    }
    monthly = packet.get("summary", {}).get("measured_volume_m3")
    limit = packet.get("summary", {}).get("monthly_reference_limit_m3")
    packet["view_totals"]["monthly_limit_percent"] = (
        str((Decimal(monthly) / Decimal(limit) * 100).quantize(Decimal("0.1")))
        if monthly is not None and limit is not None and Decimal(limit) > 0 else None
    )
    return packet


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--property-id", type=int, required=True)
    parser.add_argument("--year", type=int, required=True)
    parser.add_argument("--month", type=int, required=True, choices=range(1, 13))
    parser.add_argument("--outorga-id", type=int)
    parser.add_argument("--output", type=Path, default=Path("usage-diagnostic.json"))
    args = parser.parse_args()

    url_text = os.environ.get("TRITON_DIAGNOSTIC_DATABASE_URL", "")
    if not url_text:
        parser.error("Set TRITON_DIAGNOSTIC_DATABASE_URL to an isolated local demo/test database URL.")
    target = make_url(url_text)
    if (target.get_backend_name() != "postgresql" or target.host not in {"localhost", "127.0.0.1", "::1"}
            or target.database not in ALLOWED_DATABASES):
        parser.error("Refusing diagnostic: URL must target loopback triton_demo or triton_integration_test.")
    if args.output.exists():
        parser.error("Output file already exists; choose a new path to avoid overwriting evidence.")

    # psycopg is the backend installed in this project. A generic PostgreSQL
    # URL otherwise makes SQLAlchemy try psycopg2, which is not installed.
    if target.drivername == "postgresql":
        target = target.set(drivername="postgresql+psycopg")

    diagnostic_engine = create_engine(target, pool_pre_ping=True)
    with Session(diagnostic_engine) as db:
        if db.bind.dialect.name != "postgresql":
            parser.error("Diagnostic requires PostgreSQL; SQLite is not accepted.")
        db.connection().exec_driver_sql("SET TRANSACTION READ ONLY")
        actual_database = db.execute(text("SELECT current_database()")).scalar_one()
        if actual_database != target.database:
            parser.error("Connected database does not match TRITON_DIAGNOSTIC_DATABASE_URL.")
        prop = db.get(Property, args.property_id)
        if prop is None:
            parser.error("Property ID was not found in the isolated database.")
        query = select(Outorga).where(Outorga.property_id == prop.id)
        if args.outorga_id is not None:
            query = query.where(Outorga.id == args.outorga_id)
        permits = list(db.scalars(query.order_by(Outorga.id)).all())
        if len(permits) != 1:
            parser.error("Specify --outorga-id when the property has zero or multiple permits.")
        permit = permits[0]
        demand = db.scalar(select(MonthlyDemand).where(
            MonthlyDemand.outorga_id == permit.id, MonthlyDemand.month == args.month
        ))
        if demand is None:
            parser.error("No monthly demand is registered for this permit and month.")

        local_start = datetime.combine(date(args.year, args.month, 1), time.min, TZ)
        if args.month == 12:
            local_end = datetime(args.year + 1, 1, 1, tzinfo=TZ)
        else:
            local_end = datetime(args.year, args.month + 1, 1, tzinfo=TZ)
        today = datetime.now(TZ).date()
        effective_end = min(local_end, datetime.combine(today + timedelta(days=1), time.min, TZ)) if local_start.date() <= today else local_start
        readings = readings_for_outorga_period(db, prop.id, permit.id, local_start.astimezone(timezone.utc), effective_end.astimezone(timezone.utc))
        summary = compare_month(permit, demand, readings, args.year, args.month)

        days = {point["date"]: point for point in summary["daily"]}
        weeks = defaultdict(lambda: {"volume_m3": Decimal(0), "days_with_reading": 0, "days_in_period": 0})
        elapsed_days = max(0, (effective_end.date() - local_start.date()).days)
        for offset in range(elapsed_days):
            current = local_start.date() + timedelta(days=offset)
            week_start = ((current.day - 1) // 7) * 7 + 1
            key = f"{week_start:02d}-{min(week_start + 6, (local_end.date() - timedelta(days=1)).day):02d}"
            weeks[key]["days_in_period"] += 1
            point = days.get(current.isoformat())
            if point:
                weeks[key]["volume_m3"] += Decimal(point["volume_m3"])
                weeks[key]["days_with_reading"] += 1
        eligible = summary["eligible_intervals"]
        excluded = Counter(item["reason"] for item in summary["review_items"])
        output = {
            "diagnostic_version": 2,
            "database": actual_database,
            "property_id": prop.id,
            "outorga_id": permit.id,
            "scope": {"timezone": "America/Sao_Paulo", "year": args.year, "month": args.month,
                       "start": local_start, "end_exclusive": effective_end,
                       "full_month_end_exclusive": local_end},
            "criteria": {"filter": "dashboard entry meters and temporal outorga link", "accepted": "valid m3 intervals; non-simulated; confirmed temporal link",
                         "future": "excluded", "cross_midnight": "monthly only; not assigned to day/week", "missing_reading": "null, not zero"},
            "summary": {key: summary[key] for key in (
                "measured_volume_m3", "daily_assigned_volume_m3", "unassigned_cross_day_volume_m3",
                "unassigned_cross_day_interval_count", "reconciliation_difference_m3", "monthly_reference_limit_m3",
                "daily_reference_limit_m3", "pending_readings", "duplicate_readings", "out_of_order_readings",
                "delayed_readings", "unassigned_intervals", "status", "coverage", "period_start_date", "period_end_date")},
            "counts": {"monthly_included_intervals": len(eligible),
                       "daily_assigned_intervals": sum(1 for row in eligible if row.get("daily_assignment")),
                       "review_items": len(summary["review_items"]),
                       "review_items_by_reason": dict(excluded)},
            "daily_series": summary["daily"],
            "weekly_series": [
                {
                    "week": key,
                    **values,
                    "volume_m3": values["volume_m3"] if values["days_with_reading"] else None,
                }
                for key, values in sorted(weeks.items())
            ],
            "intervals": [{key: serializable(interval.get(key)) for key in (
                "reading_id", "hydrometer_id", "interval_start_at", "observed_at", "volume_m3", "flow_m3_h",
                "unit", "source", "quality", "outorga_link_id", "resolved_outorga_id", "daily_assignment")}
                for interval in eligible],
            "review_items": [{key: serializable(item.get(key)) for key in (
                "reading_id", "hydrometer_id", "outorga_link_id", "interval_start_at", "observed_at", "volume_m3",
                "flow_m3_h", "unit", "source", "quality", "reason")} for item in summary["review_items"]],
        }
        property_id = prop.id
        outorga_id = permit.id
        db.rollback()
    output = sanitize_packet(output)
    args.output.write_text(json.dumps(output, ensure_ascii=False, indent=2, default=serializable), encoding="utf-8")
    diagnostic_engine.dispose()
    print(f"Read-only diagnostic written: {args.output}; database={target.database}; property_id={property_id}; outorga_id={outorga_id}")


if __name__ == "__main__":
    main()
