"""Drop alert tables removed from the system."""
from alembic import context, op
import sqlalchemy as sa

revision = "0012_drop_alerts"
down_revision = "0011_meter_coordinates"
branch_labels = None
depends_on = None


def upgrade():
    if context.is_offline_mode():
        op.drop_table("alert_evaluations")
        op.drop_table("alerts")
        return
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "alert_evaluations" in tables:
        op.drop_table("alert_evaluations")
    if "alerts" in tables:
        op.drop_table("alerts")


def downgrade():
    raise RuntimeError("Reversão bloqueada: módulo de alertas removido permanentemente do sistema.")
