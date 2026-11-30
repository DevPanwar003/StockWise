"""Index series-level requests against saved runs."""
from alembic import op

revision = "0004_model_series"
down_revision = "0003_scenario_runs"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index("ix_model_runs_series_lookup", "model_runs",
                    ["dataset_version", "status", "finished_at"])


def downgrade():
    op.drop_index("ix_model_runs_series_lookup", table_name="model_runs")

