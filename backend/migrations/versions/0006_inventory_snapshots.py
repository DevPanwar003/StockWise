"""Versioned inventory snapshots independent of sales and forecasts."""
from alembic import op
import sqlalchemy as sa

revision = "0006_inventory_snapshots"
down_revision = "0005_planning_forecasts"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("inventory_snapshots",
                    sa.Column("id", sa.String(36), primary_key=True),
                    sa.Column("dataset_version", sa.Integer(), sa.ForeignKey("dataset_versions.version"), nullable=False),
                    sa.Column("source", sa.String(12), nullable=False),
                    sa.Column("snapshot_date", sa.String(10), nullable=False),
                    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
                    sa.Column("payload", sa.JSON(), nullable=False))
    op.create_index("ix_inventory_snapshots_dataset_version", "inventory_snapshots", ["dataset_version"])
    op.create_table("active_inventory",
                    sa.Column("dataset_version", sa.Integer(), sa.ForeignKey("dataset_versions.version"), primary_key=True),
                    sa.Column("snapshot_id", sa.String(36), sa.ForeignKey("inventory_snapshots.id"), nullable=True))


def downgrade():
    op.drop_table("active_inventory")
    op.drop_table("inventory_snapshots")
