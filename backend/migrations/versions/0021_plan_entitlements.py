"""Persist one subscription and manual billing references per dedicated workspace."""
import os
from uuid import UUID

import sqlalchemy as sa
from alembic import op

revision = "0021_plan_entitlements"
down_revision = "0020_business_onboarding"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    tenant = str(UUID(connection.scalar(sa.text("SELECT tenant_id FROM workspace_identity WHERE singleton=1"))))
    op.create_table(
        "workspace_subscriptions",
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("workspace_identity.tenant_id"), primary_key=True),
        sa.Column("plan", sa.String(16), nullable=False),
        sa.Column("state", sa.String(12), nullable=False),
        sa.Column("valid_until", sa.Date(), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.CheckConstraint(f"tenant_id = '{tenant}'"),
        sa.CheckConstraint("plan IN ('starter','professional','enterprise')"),
        sa.CheckConstraint("state IN ('trial','active','expired','suspended')"),
        sa.CheckConstraint("revision >= 1"),
        sa.CheckConstraint("state NOT IN ('trial','active') OR valid_until IS NOT NULL"),
    )
    op.create_table(
        "manual_billing_records",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("workspace_identity.tenant_id"), nullable=False),
        sa.Column("reference", sa.String(120), nullable=False),
        sa.Column("amount", sa.Numeric(14, 3), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True)),
        sa.Column("confirmed_by", sa.String(255)),
        sa.UniqueConstraint("tenant_id", "reference", name="uq_manual_bill_reference"),
        sa.CheckConstraint(f"tenant_id = '{tenant}'"),
        sa.CheckConstraint("amount >= 0 AND period_end >= period_start"),
        sa.CheckConstraint("(confirmed_at IS NULL AND confirmed_by IS NULL) OR (confirmed_at IS NOT NULL AND confirmed_by IS NOT NULL)"),
    )
    if connection.dialect.name == "postgresql":
        runtime = op.get_context().config.attributes.get("runtime_role", os.getenv("STOCKWISE_DB_RUNTIME_ROLE"))
        for table in ("workspace_subscriptions", "manual_billing_records"):
            op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
            op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
            predicate = f"tenant_id = '{tenant}'"
            op.execute(f"CREATE POLICY stockwise_workspace ON {table} USING ({predicate}) WITH CHECK ({predicate})")
            if runtime:
                role = connection.dialect.identifier_preparer.quote_identifier(runtime)
                op.execute(f"GRANT SELECT, INSERT, UPDATE ON {table} TO {role}")


def downgrade():
    raise RuntimeError("Restore a verified pre-migration backup to roll back subscription records.")
