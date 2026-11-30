"""Persist versioned forecast training runs."""
from alembic import op
import sqlalchemy as sa

revision = "0002_model_runs"
down_revision = "0001_datasets"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "model_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("dataset_version", sa.Integer, sa.ForeignKey("dataset_versions.version"), nullable=False),
        sa.Column("product", sa.Text, nullable=False),
        sa.Column("store", sa.Text),
        sa.Column("seed", sa.Integer, nullable=False),
        sa.Column("pipeline_version", sa.String(30), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("result", sa.JSON),
        sa.Column("error", sa.String(300)),
        sa.Column("selected_model", sa.String(30)),
    )
    op.create_index("ix_model_runs_dataset_version", "model_runs", ["dataset_version"])


def downgrade():
    op.drop_index("ix_model_runs_dataset_version", table_name="model_runs")
    op.drop_table("model_runs")

