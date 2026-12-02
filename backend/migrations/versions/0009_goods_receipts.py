"""Add staged goods receipts and append-only stock movements."""
from alembic import op
import sqlalchemy as sa

revision = "0009_goods_receipts"
down_revision = "0008_purchase_orders"
branch_labels = None
depends_on = None

ORDER_EVENTS = "'created','converted','edited','issued','cancelled'"
RECEIPT_EVENTS = "'receipt_draft','receipt_edited','receipt_posted','receipt_corrected'"


def event_kinds(kinds):
    with op.batch_alter_table("purchasing_events") as batch:
        batch.drop_constraint("ck_po_event_kind", type_="check")
        batch.create_check_constraint("ck_po_event_kind", f"kind IN ({kinds})")


def upgrade():
    event_kinds(ORDER_EVENTS + "," + RECEIPT_EVENTS)
    op.create_table("goods_receipts",
                    sa.Column("id", sa.String(36), primary_key=True),
                    sa.Column("order_id", sa.String(36), sa.ForeignKey("purchase_orders.id"), nullable=False),
                    sa.Column("supplier_id", sa.String(36), sa.ForeignKey("suppliers.id"), nullable=False),
                    sa.Column("delivery_reference", sa.String(120), nullable=False),
                    sa.Column("actual_date", sa.Date(), nullable=False),
                    sa.Column("status", sa.String(10), nullable=False),
                    sa.Column("revision", sa.Integer(), nullable=False),
                    sa.Column("corrects_id", sa.String(36), sa.ForeignKey("goods_receipts.id")),
                    sa.Column("reason", sa.String(500)),
                    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
                    sa.Column("posted_at", sa.DateTime(timezone=True)),
                    sa.UniqueConstraint("supplier_id", "delivery_reference", name="uq_supplier_delivery_reference"),
                    sa.CheckConstraint("length(trim(delivery_reference)) > 0 AND revision > 0", name="ck_receipt_identity"),
                    sa.CheckConstraint("(status = 'draft' AND posted_at IS NULL AND corrects_id IS NULL) OR "
                                       "(status = 'posted' AND posted_at IS NOT NULL)", name="ck_receipt_status"),
                    sa.CheckConstraint("corrects_id IS NULL OR (reason IS NOT NULL AND length(trim(reason)) > 0)",
                                       name="ck_receipt_correction_reason"))
    op.create_index("ix_goods_receipts_order", "goods_receipts", ["order_id"])
    op.create_table("goods_receipt_lines",
                    sa.Column("id", sa.String(36), primary_key=True),
                    sa.Column("receipt_id", sa.String(36), sa.ForeignKey("goods_receipts.id"), nullable=False),
                    sa.Column("order_line_id", sa.String(36), sa.ForeignKey("purchase_order_lines.id"), nullable=False),
                    sa.Column("quantity", sa.Integer(), nullable=False),
                    sa.UniqueConstraint("receipt_id", "order_line_id", name="uq_receipt_order_line"),
                    sa.CheckConstraint("quantity BETWEEN 1 AND 1000000", name="ck_receipt_quantity"))
    op.create_index("ix_goods_receipt_lines_order", "goods_receipt_lines", ["order_line_id"])
    op.create_table("inventory_movements",
                    sa.Column("id", sa.String(36), primary_key=True),
                    sa.Column("receipt_line_id", sa.String(36), sa.ForeignKey("goods_receipt_lines.id"),
                              nullable=False, unique=True),
                    sa.Column("stock_item_id", sa.String(36), sa.ForeignKey("stock_items.id"), nullable=False),
                    sa.Column("quantity_delta", sa.Integer(), nullable=False),
                    sa.Column("effective_date", sa.Date(), nullable=False),
                    sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
                    sa.CheckConstraint("quantity_delta <> 0 AND quantity_delta BETWEEN -1000000 AND 1000000",
                                       name="ck_movement_delta"))
    op.create_index("ix_movements_stock_date", "inventory_movements", ["stock_item_id", "effective_date"])


def downgrade():
    if op.get_bind().execute(sa.text("SELECT 1 FROM purchasing_events WHERE kind IN (" + RECEIPT_EVENTS + ") LIMIT 1")).first():
        raise RuntimeError("Receipt audit history exists. Downgrade would discard purchasing evidence.")
    op.drop_table("inventory_movements")
    op.drop_table("goods_receipt_lines")
    op.drop_table("goods_receipts")
    event_kinds(ORDER_EVENTS)
