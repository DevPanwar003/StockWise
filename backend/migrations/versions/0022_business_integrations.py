"""Record reviewed integrations and incremental sales lineage."""
import os
from uuid import UUID

import sqlalchemy as sa
from alembic import op

revision = "0022_business_integrations"
down_revision = "0021_plan_entitlements"
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    tenant = str(UUID(conn.scalar(sa.text("SELECT tenant_id FROM workspace_identity WHERE singleton=1"))))
    op.add_column("stock_items", sa.Column("unit", sa.String(20), nullable=True))
    op.add_column("dataset_versions", sa.Column("incremental_base", sa.Integer(), nullable=True))
    op.add_column("dataset_versions", sa.Column("incremental_digest", sa.String(64), nullable=True))
    op.create_index("ix_dataset_incremental", "dataset_versions", ["incremental_base", "incremental_digest"])
    op.create_table(
        "integration_imports",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("workspace_identity.tenant_id"), nullable=False, server_default=tenant),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("dataset_version", sa.Integer(), sa.ForeignKey("dataset_versions.version"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.CheckConstraint(f"tenant_id = '{tenant}'"),
        sa.CheckConstraint("kind IN ('products','suppliers')"),
    )
    if conn.dialect.name == "postgresql":
        op.execute("ALTER TABLE integration_imports ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE integration_imports FORCE ROW LEVEL SECURITY")
        predicate = f"tenant_id = '{tenant}'"
        op.execute(f"CREATE POLICY stockwise_workspace ON integration_imports USING ({predicate}) WITH CHECK ({predicate})")
        runtime = op.get_context().config.attributes.get("runtime_role", os.getenv("STOCKWISE_DB_RUNTIME_ROLE"))
        if runtime:
            role = conn.dialect.identifier_preparer.quote_identifier(runtime)
            op.execute(f"GRANT SELECT, INSERT ON integration_imports TO {role}")


def downgrade():
    raise RuntimeError("Restore a verified pre-migration backup to roll back business integrations.")
