"""Simplify database schema to core operational tables (remove volatile scraping and legacy tables)."""
from alembic import context, op
import sqlalchemy as sa

revision = "0013_simplify_schema"
down_revision = "0012_drop_alerts"
branch_labels = None
depends_on = None

TABLES_TO_DROP = (
    "level_image_review_revisions",
    "level_image_reviews",
    "collection_runs",
    "meteorological_observations",
    "meteorological_stations",
    "energy_tariffs",
    "stage_volume_curves",
    "balance_flow_evidence",
    "monthly_balances",
    "totalizer_events",
    "demand_revisions",
    "record_revisions",
    "normalized_telemetry",
    "hydrometer_outorga_links",
)


def upgrade():
    if context.is_offline_mode():
        op.drop_column("level_readings", "image_review_id")
        for table in TABLES_TO_DROP:
            op.drop_table(table)
        return

    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    # Preserve any active hydrometer->outorga link directly on hydrometers.outorga_id
    if "hydrometer_outorga_links" in tables and "hydrometers" in tables:
        bind.execute(sa.text("""
            UPDATE hydrometers h
            SET outorga_id = l.outorga_id
            FROM (
                SELECT DISTINCT ON (hydrometer_id) hydrometer_id, outorga_id
                FROM hydrometer_outorga_links
                ORDER BY hydrometer_id, valid_from_at DESC
            ) l
            WHERE h.id = l.hydrometer_id AND h.outorga_id IS NULL
        """))

    if "level_readings" in tables:
        lr_cols = {c["name"] for c in inspector.get_columns("level_readings")}
        if "image_review_id" in lr_cols:
            op.drop_column("level_readings", "image_review_id")

    for table in TABLES_TO_DROP:
        if table in tables:
            op.drop_table(table)


def downgrade():
    raise RuntimeError("Reversão bloqueada: simplificação definitiva do esquema do banco.")
