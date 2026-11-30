"""Create versioned dataset storage and seed the workspace pointer."""
from alembic import op
import sqlalchemy as sa

revision = "0001_datasets"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "dataset_versions",
        sa.Column("version", sa.Integer, primary_key=True),
        sa.Column("id", sa.String(36), nullable=False, unique=True),
        sa.Column("filename", sa.String(200), nullable=False),
        sa.Column("bytes", sa.BigInteger, nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("preview", sa.JSON, nullable=False),
        sa.Column("mapping", sa.JSON),
        sa.Column("report", sa.JSON),
        sa.Column("report_id", sa.String(36)),
        sa.Column("activated_at", sa.DateTime(timezone=True)),
    )
    workspace = op.create_table(
        "workspace_dataset",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=False),
        sa.Column("active_version", sa.Integer, sa.ForeignKey("dataset_versions.version")),
    )
    op.bulk_insert(workspace, [{"id": 1, "active_version": None}])


def downgrade():
    op.drop_table("workspace_dataset")
    op.drop_table("dataset_versions")

