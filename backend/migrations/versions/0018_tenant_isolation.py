"""Backfill identities and restrict each database to its own business rows."""
import os
from uuid import UUID

import sqlalchemy as sa
from alembic import op

from stockwise.tenant_models import LEGACY_TENANT

revision = "0018_tenant_isolation"
down_revision = "0017_application_sessions"
branch_labels = None
depends_on = None
BUSINESS_TABLES = (
    "active_inventory", "alert_events", "alerts", "dataset_stock_mappings", "dataset_versions",
    "decision_events", "decision_outcome_links", "decisions", "goods_receipt_lines", "goods_receipts",
    "inventory_ledger_accounts", "inventory_movements", "inventory_reconciliations", "inventory_snapshots",
    "invoice_receipt_allocations", "model_runs", "monitoring_runs", "monitoring_schedule",
    "planning_forecasts", "purchase_invoice_lines", "purchase_invoices", "purchase_order_lines",
    "purchase_orders", "purchasing_events", "report_snapshots", "scenario_runs", "stock_items",
    "supplier_items", "suppliers", "workspace_dataset",
)


def upgrade():
    connection = op.get_bind()
    tenant = str(UUID(op.get_context().config.attributes.get("workspace_id", LEGACY_TENANT)))
    op.create_table(
        "tenants", sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("enabled", sa.Boolean, nullable=False),
    )
    op.create_table(
        "tenant_memberships",
        sa.Column("issuer", sa.String(255), primary_key=True),
        sa.Column("subject", sa.String(255), primary_key=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False),
    )
    op.create_table(
        "workspace_identity",
        sa.Column("singleton", sa.Integer, primary_key=True, autoincrement=False),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id"), nullable=False, unique=True),
        sa.CheckConstraint("singleton = 1"),
    )
    connection.execute(sa.text("INSERT INTO tenants (id, enabled) VALUES (:id, true)"), {"id": tenant})
    connection.execute(sa.text("INSERT INTO workspace_identity (singleton, tenant_id) VALUES (1, :id)"), {"id": tenant})
    # Existing cookies have no membership binding. Require a fresh signed assertion.
    op.execute("DELETE FROM application_sessions")
    with op.batch_alter_table("application_sessions") as batch:
        batch.add_column(sa.Column("tenant_id", sa.String(36), nullable=False))
        batch.create_foreign_key("fk_application_sessions_tenant", "tenants", ["tenant_id"], ["id"])
    postgres = connection.dialect.name == "postgresql"
    preparer = connection.dialect.identifier_preparer
    for name in BUSINESS_TABLES:
        op.add_column(name, sa.Column(
            "tenant_id", sa.String(36), sa.CheckConstraint(f"tenant_id = '{tenant}'"),
            nullable=False, server_default=tenant,
        ))
        if postgres:
            op.create_foreign_key(f"fk_{name}_workspace", name, "workspace_identity", ["tenant_id"], ["tenant_id"])
            table = preparer.quote(name)
            op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
            op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
            predicate = f"tenant_id = '{tenant}'"
            op.execute(f"CREATE POLICY stockwise_workspace ON {table} USING ({predicate}) WITH CHECK ({predicate})")

    runtime = op.get_context().config.attributes.get("runtime_role", os.getenv("STOCKWISE_DB_RUNTIME_ROLE")) if postgres else None
    if runtime:
        role = preparer.quote_identifier(runtime)
        if connection.scalar(sa.text("SELECT current_user")) == runtime:
            raise ValueError("The migration and runtime roles must be different.")
        op.execute(f"GRANT USAGE ON SCHEMA public TO {role}")
        for name in (*BUSINESS_TABLES, "application_sessions"):
            op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {preparer.quote(name)} TO {role}")
        op.execute(f"GRANT SELECT ON tenants, tenant_memberships, workspace_identity TO {role}")
        op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {role}")


def downgrade():
    raise RuntimeError("Tenant isolation cannot be downgraded safely; restore a verified pre-migration backup.")
