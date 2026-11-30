"""Store immutable scenario snapshots."""
from alembic import op
import sqlalchemy as sa

revision = "0003_scenario_runs"
down_revision = "0002_model_runs"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "scenario_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("dataset_version", sa.Integer, sa.ForeignKey("dataset_versions.version"), nullable=False),
        sa.Column("name", sa.String(120)),
        sa.Column("scope", sa.Text, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("result", sa.JSON, nullable=False),
    )
    op.create_index("ix_scenario_runs_created_at", "scenario_runs", ["created_at"])


def downgrade():
    op.drop_index("ix_scenario_runs_created_at", table_name="scenario_runs")
    op.drop_table("scenario_runs")

