"""Add invoice documents, matched lines and allocations against posted receipts."""
from alembic import op
import sqlalchemy as sa

revision = "0010_purchase_invoices"
down_revision = "0009_goods_receipts"
branch_labels = None
depends_on = None

PREVIOUS = "'created','converted','edited','issued','cancelled','receipt_draft','receipt_edited','receipt_posted','receipt_corrected'"
INVOICE_EVENTS = "'invoice_draft','invoice_edited','invoice_posted','invoice_credit'"


def event_kinds(kinds):
    with op.batch_alter_table("purchasing_events") as batch:
        batch.drop_constraint("ck_po_event_kind", type_="check")
        batch.create_check_constraint("ck_po_event_kind", f"kind IN ({kinds})")


def upgrade():
    event_kinds(PREVIOUS + "," + INVOICE_EVENTS)
    op.create_table("purchase_invoices",
                    sa.Column("id", sa.String(36), primary_key=True),
                    sa.Column("order_id", sa.String(36), sa.ForeignKey("purchase_orders.id"), nullable=False),
                    sa.Column("supplier_id", sa.String(36), sa.ForeignKey("suppliers.id"), nullable=False),
                    sa.Column("invoice_number", sa.String(120), nullable=False),
                    sa.Column("currency", sa.String(3), nullable=False),
                    sa.Column("invoice_date", sa.Date(), nullable=False),
                    sa.Column("status", sa.String(10), nullable=False),
                    sa.Column("revision", sa.Integer(), nullable=False),
                    sa.Column("credit_of_id", sa.String(36), sa.ForeignKey("purchase_invoices.id")),
                    sa.Column("reason", sa.String(500)),
                    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
                    sa.Column("posted_at", sa.DateTime(timezone=True)),
                    sa.UniqueConstraint("supplier_id", "invoice_number", name="uq_supplier_invoice_number"),
                    sa.CheckConstraint("length(trim(invoice_number)) > 0 AND revision > 0 AND length(currency) = 3",
                                       name="ck_invoice_identity"),
                    sa.CheckConstraint("(status = 'draft' AND posted_at IS NULL AND credit_of_id IS NULL) OR "
                                       "(status = 'posted' AND posted_at IS NOT NULL)", name="ck_invoice_status"),
                    sa.CheckConstraint("credit_of_id IS NULL OR (reason IS NOT NULL AND length(trim(reason)) > 0)",
                                       name="ck_invoice_credit_reason"))
    op.create_index("ix_purchase_invoices_order", "purchase_invoices", ["order_id"])
    op.create_table("purchase_invoice_lines",
                    sa.Column("id", sa.String(36), primary_key=True),
                    sa.Column("invoice_id", sa.String(36), sa.ForeignKey("purchase_invoices.id"), nullable=False),
                    sa.Column("order_line_id", sa.String(36), sa.ForeignKey("purchase_order_lines.id"), nullable=False),
                    sa.Column("credit_of_line_id", sa.String(36), sa.ForeignKey("purchase_invoice_lines.id")),
                    sa.Column("unit_cost", sa.Numeric(9, 3), nullable=False),
                    sa.Column("tax", sa.Numeric(13, 3), nullable=False),
                    sa.Column("discount", sa.Numeric(13, 3), nullable=False),
                    sa.CheckConstraint("unit_cost BETWEEN 0 AND 100000 AND tax BETWEEN 0 AND 1000000000 "
                                       "AND discount BETWEEN 0 AND 1000000000", name="ck_invoice_amounts"))
    op.create_index("ix_purchase_invoice_lines_invoice", "purchase_invoice_lines", ["invoice_id"])
    op.create_index("ix_invoice_credit_lines", "purchase_invoice_lines", ["credit_of_line_id"])
    op.create_table("invoice_receipt_allocations",
                    sa.Column("invoice_line_id", sa.String(36), sa.ForeignKey("purchase_invoice_lines.id"), primary_key=True),
                    sa.Column("receipt_line_id", sa.String(36), sa.ForeignKey("goods_receipt_lines.id"), nullable=False),
                    sa.Column("quantity", sa.Integer(), nullable=False),
                    sa.CheckConstraint("quantity BETWEEN 1 AND 1000000", name="ck_invoice_quantity"))
    op.create_index("ix_invoice_allocations_receipt", "invoice_receipt_allocations", ["receipt_line_id"])


def downgrade():
    if op.get_bind().execute(sa.text("SELECT 1 FROM purchasing_events WHERE kind IN (" + INVOICE_EVENTS + ") LIMIT 1")).first():
        raise RuntimeError("Invoice audit history exists. Downgrade would discard purchasing evidence.")
    op.drop_table("invoice_receipt_allocations")
    op.drop_table("purchase_invoice_lines")
    op.drop_table("purchase_invoices")
    event_kinds(PREVIOUS)
