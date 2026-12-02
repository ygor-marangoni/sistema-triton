from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import sys

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db.base import Base
from app.models import EnergyTariff, Hydrometer, HydrometerReading, LevelReading, MonthlyBalance, NormalizedTelemetry, User
from app.services.demo_seed import select_demo_owner, validate_demo_database
from scripts.seed_ufu_demo import seed_ufu_property_data


def test_demo_database_guard_refuses_primary_and_nonlocal_targets():
    with pytest.raises(ValueError):
        validate_demo_database("development", "postgresql://u:p@localhost/triton", "triton")
    with pytest.raises(ValueError):
        validate_demo_database("production", "postgresql://u:p@localhost/triton_demo", "triton_demo")
    with pytest.raises(ValueError):
        validate_demo_database("test", "postgresql://u:p@example.com/triton_demo", "triton_demo")
    assert validate_demo_database("test", "postgresql://u:p@localhost/triton_integration_test", "triton_integration_test") == "triton_integration_test"


def test_demo_owner_selection_does_not_fall_back_to_first_user():
    class Query:
        def filter_by(self, **kwargs):
            assert kwargs == {"email": "demo@example.com"}
            return self
        def first(self):
            return None
    class Database:
        def query(self, model):
            assert model is User
            return Query()
    assert select_demo_owner(Database(), User) is None


def test_demo_seed_is_additive_idempotent_and_marks_generated_rows_synthetic():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        owner = User(name="Fixture demo", email="demo@example.com", password_hash="test-hash",
                     cpf_encrypted="synthetic", cpf_fingerprint="synthetic-demo-fingerprint",
                     business_address="Fixture", role="user")
        db.add(owner)
        db.commit()
        prop = seed_ufu_property_data(db, owner)
        meter = db.scalar(select(Hydrometer).where(Hydrometer.reservoir_id == prop.reservoirs[0].id, Hydrometer.kind == "entrada"))
        generated = db.scalars(select(HydrometerReading).where(HydrometerReading.hydrometer_id == meter.id)).all()
        assert generated and all(row.source == "simulada" and row.quality == "synthetic_demo" for row in generated)
        assert db.scalar(select(func.count()).select_from(NormalizedTelemetry).where(NormalizedTelemetry.property_id == prop.id)) > 0
        assert db.scalar(select(func.count()).select_from(EnergyTariff).where(EnergyTariff.property_id == prop.id)) == 4
        assert db.scalar(select(func.count()).select_from(MonthlyBalance)) == 0

        protected = HydrometerReading(hydrometer_id=meter.id, volume_m3=Decimal("7.000"), flow_m3_h=Decimal("1.000"),
                                      interval_start_at=datetime(2026, 11, 30, 10, tzinfo=timezone.utc),
                                      observed_at=datetime(2026, 11, 30, 11, tzinfo=timezone.utc), source="manual",
                                      unit="m?", external_id="user-created-row", quality="revisada")
        user_tariff = EnergyTariff(property_id=prop.id, distributor="user tariff", tariff_class="manual",
                                   modality="manual", value_brl_kwh=Decimal("0.100000"), valid_from=datetime(2026, 1, 1).date(),
                                   source="manual", created_by_id=owner.id)
        db.add_all([protected, user_tariff])
        db.commit()
        reading_id, tariff_id = protected.id, user_tariff.id
        initial_counts = (db.scalar(select(func.count()).select_from(HydrometerReading)),
                          db.scalar(select(func.count()).select_from(LevelReading)),
                          db.scalar(select(func.count()).select_from(NormalizedTelemetry)),
                          db.scalar(select(func.count()).select_from(EnergyTariff)))
        seed_ufu_property_data(db, owner)
        assert db.get(HydrometerReading, reading_id) is not None
        assert db.get(EnergyTariff, tariff_id) is not None
        after_counts = (db.scalar(select(func.count()).select_from(HydrometerReading)),
                        db.scalar(select(func.count()).select_from(LevelReading)),
                        db.scalar(select(func.count()).select_from(NormalizedTelemetry)),
                        db.scalar(select(func.count()).select_from(EnergyTariff)))
        assert after_counts == initial_counts
    engine.dispose()
