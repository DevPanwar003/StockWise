"""Persist alert occurrences and audit transitions."""
from alembic import op
import sqlalchemy as sa

revision = "0012_alerts"
down_revision = "0011_inventory_ledger"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("alerts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("identity", sa.String(64), nullable=False),
        sa.Column("occurrence", sa.Integer(), nullable=False),
        sa.Column("dataset_version", sa.Integer(), sa.ForeignKey("dataset_versions.version"), nullable=False),
        sa.Column("product", sa.String(4096), nullable=False), sa.Column("store", sa.String(4096)),
        sa.Column("category", sa.String(32), nullable=False), sa.Column("severity", sa.String(12), nullable=False),
        sa.Column("status", sa.String(16), nullable=False), sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cleared_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("identity", "occurrence", name="uq_alert_occurrence"))
    op.create_index("ix_alert_scope", "alerts", ["dataset_version", "status"])
    op.create_table("alert_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("alert_id", sa.String(36), sa.ForeignKey("alerts.id"), nullable=False),
        sa.Column("prior", sa.String(16)), sa.Column("state", sa.String(16), nullable=False),
        sa.Column("actor", sa.String(20), nullable=False), sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_alert_events_history", "alert_events", ["alert_id", "id"])


def downgrade():
    if op.get_bind().execute(sa.text("select 1 from alerts limit 1")).first():
        raise RuntimeError("Alert history exists. Downgrade would discard audit records.")
    op.drop_table("alert_events")
    op.drop_table("alerts")
