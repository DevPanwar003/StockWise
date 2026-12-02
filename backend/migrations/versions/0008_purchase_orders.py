"""Add purchase order drafts, frozen lines and purchasing audit events."""
from alembic import op
import sqlalchemy as sa

revision = "0008_purchase_orders"
down_revision = "0007_supplier_management"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("purchase_orders",
                    sa.Column("id", sa.String(36), primary_key=True),
                    sa.Column("order_number", sa.String(120), unique=True, nullable=False),
                    sa.Column("supplier_id", sa.String(36), sa.ForeignKey("suppliers.id"), nullable=False),
                    sa.Column("supplier_snapshot", sa.JSON(), nullable=False),
                    sa.Column("dataset_version", sa.Integer(), sa.ForeignKey("dataset_versions.version"), nullable=False),
                    sa.Column("currency", sa.String(3), nullable=False),
                    sa.Column("status", sa.String(12), nullable=False),
                    sa.Column("revision", sa.Integer(), nullable=False),
                    sa.Column("source_plan_id", sa.String(64), unique=True),
                    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
                    sa.CheckConstraint("status IN ('draft', 'issued', 'cancelled')", name="ck_purchase_order_status"),
                    sa.CheckConstraint("revision > 0", name="ck_purchase_order_revision"),
                    sa.CheckConstraint("length(currency) = 3 AND upper(currency) = currency", name="ck_po_currency"),
                    sa.CheckConstraint("length(trim(order_number)) > 0", name="ck_po_number"))
    op.create_index("ix_purchase_order_status", "purchase_orders", ["status", "created_at"])
    op.create_table("purchase_order_lines",
                    sa.Column("id", sa.String(36), primary_key=True),
                    sa.Column("order_id", sa.String(36), sa.ForeignKey("purchase_orders.id"), nullable=False),
                    sa.Column("stock_item_id", sa.String(36), sa.ForeignKey("stock_items.id"), nullable=False),
                    sa.Column("supplier_item_id", sa.String(36), sa.ForeignKey("supplier_items.id"), nullable=False),
                    sa.Column("quantity", sa.Integer(), nullable=False),
                    sa.Column("unit_cost", sa.Numeric(8, 2), nullable=False),
                    sa.Column("promised_date", sa.Date(), nullable=False),
                    sa.Column("terms", sa.JSON(), nullable=False),
                    sa.UniqueConstraint("order_id", "stock_item_id", name="uq_po_stock"),
                    sa.CheckConstraint("quantity BETWEEN 1 AND 1000000", name="ck_po_line_quantity"),
                    sa.CheckConstraint("unit_cost BETWEEN 0 AND 100000", name="ck_po_line_cost"))
    op.create_table("purchasing_events",
                    sa.Column("id", sa.String(36), primary_key=True),
                    sa.Column("order_id", sa.String(36), sa.ForeignKey("purchase_orders.id"), nullable=False),
                    sa.Column("kind", sa.String(20), nullable=False),
                    sa.Column("request_key", sa.String(36), nullable=False, unique=True),
                    sa.Column("request_hash", sa.String(64), nullable=False),
                    sa.Column("response", sa.JSON(), nullable=False),
                    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
                    sa.CheckConstraint("kind IN ('created','converted','edited','issued','cancelled')", name="ck_po_event_kind"))
    op.create_index("ix_purchasing_events_order", "purchasing_events", ["order_id", "created_at"])


def downgrade():
    op.drop_table("purchasing_events")
    op.drop_table("purchase_order_lines")
    op.drop_table("purchase_orders")
