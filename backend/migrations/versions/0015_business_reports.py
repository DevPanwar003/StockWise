"""Add report schedules and immutable business report snapshots."""
import sqlalchemy as sa
from alembic import op

revision = "0015_business_reports"
down_revision = "0014_decisions"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("monitoring_runs", sa.Column("job_id", sa.Integer(), nullable=False, server_default="1"))
    op.create_index("ix_monitoring_job_status", "monitoring_runs", ["job_id", "status", "id"])
    schedule = sa.table("monitoring_schedule", sa.column("id", sa.Integer()), sa.column("configuration", sa.JSON()))
    op.bulk_insert(schedule, [{"id": identifier, "configuration": {}} for identifier in (2, 3, 4)])
    op.create_table(
        "report_snapshots", sa.Column("run_id", sa.Integer(), sa.ForeignKey("monitoring_runs.id"), primary_key=True),
        sa.Column("cadence", sa.String(8), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False), sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("scheduled_key", sa.String(64), unique=True), sa.Column("payload", sa.JSON(), nullable=False),
    )
    op.create_index("ix_report_cadence_period", "report_snapshots", ["cadence", "period_end"])


def downgrade():
    op.drop_table("report_snapshots")
    op.execute("DELETE FROM monitoring_runs WHERE job_id IN (2, 3, 4)")
    op.execute("DELETE FROM monitoring_schedule WHERE id IN (2, 3, 4)")
    op.drop_index("ix_monitoring_job_status", table_name="monitoring_runs")
    with op.batch_alter_table("monitoring_runs") as table:
        table.drop_column("job_id")
