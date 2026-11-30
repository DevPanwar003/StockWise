"""Persist the Forecast Studio selection for each dataset and series."""
from alembic import op
import sqlalchemy as sa

revision = "0005_planning_forecasts"
down_revision = "0004_model_series"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("planning_forecasts",
                    sa.Column("series_id", sa.String(64), primary_key=True),
                    sa.Column("run_id", sa.String(36), sa.ForeignKey("model_runs.id"), nullable=False),
                    sa.Column("model", sa.String(30), nullable=False),
                    sa.Column("artifact_version", sa.String(64), nullable=False),
                    sa.Column("origin", sa.Integer(), nullable=False),
                    sa.Column("values", sa.JSON(), nullable=False))


def downgrade():
    op.drop_table("planning_forecasts")
