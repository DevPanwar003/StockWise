"""Persist monitoring schedule, leases and execution history."""
import sqlalchemy as sa
from alembic import op

revision = "0013_monitoring"
down_revision = "0012_alerts"
branch_labels = None
depends_on = None


def upgrade():
    schedule = op.create_table(
        "monitoring_schedule", sa.Column("id", sa.Integer, primary_key=True, autoincrement=False),
        sa.Column("configuration", sa.JSON, nullable=False), sa.Column("next_at", sa.DateTime(timezone=True)),
    )
    op.bulk_insert(schedule, [{"id": 1, "configuration": {}}])
    op.create_table(
        "monitoring_runs", sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("trigger", sa.String(12), nullable=False), sa.Column("status", sa.String(12), nullable=False),
        sa.Column("configuration", sa.JSON, nullable=False),
        sa.Column("queued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)), sa.Column("ended_at", sa.DateTime(timezone=True)),
        sa.Column("duration_seconds", sa.Integer), sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("lease", sa.String(36)), sa.Column("leased_until", sa.DateTime(timezone=True)),
        sa.Column("error", sa.String(200)), sa.Column("result", sa.JSON),
    )
    op.create_index("ix_monitoring_status", "monitoring_runs", ["status", "id"])


def downgrade():
    op.drop_table("monitoring_runs")
    op.drop_table("monitoring_schedule")
