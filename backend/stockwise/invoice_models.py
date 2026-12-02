"""Purchase invoices and receipt allocations with exact decimal amounts."""
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, DateTime, ForeignKey, Index, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base, utc_now


class PurchaseInvoice(Base):
    __tablename__ = "purchase_invoices"
    __table_args__ = (UniqueConstraint("supplier_id", "invoice_number", name="uq_supplier_invoice_number"),
                      Index("ix_purchase_invoices_order", "order_id"))

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("purchase_orders.id"))
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.id"))
    invoice_number: Mapped[str] = mapped_column(String(120))
    currency: Mapped[str] = mapped_column(String(3))
    invoice_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10))
    revision: Mapped[int]
    credit_of_id: Mapped[str | None] = mapped_column(ForeignKey("purchase_invoices.id"))
    reason: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PurchaseInvoiceLine(Base):
    __tablename__ = "purchase_invoice_lines"
    __table_args__ = (Index("ix_purchase_invoice_lines_invoice", "invoice_id"),
                      Index("ix_invoice_credit_lines", "credit_of_line_id"))

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    invoice_id: Mapped[str] = mapped_column(ForeignKey("purchase_invoices.id"))
    order_line_id: Mapped[str] = mapped_column(ForeignKey("purchase_order_lines.id"))
    credit_of_line_id: Mapped[str | None] = mapped_column(ForeignKey("purchase_invoice_lines.id"))
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(9, 3))
    tax: Mapped[Decimal] = mapped_column(Numeric(13, 3))
    discount: Mapped[Decimal] = mapped_column(Numeric(13, 3))


class InvoiceReceiptAllocation(Base):
    __tablename__ = "invoice_receipt_allocations"
    __table_args__ = (Index("ix_invoice_allocations_receipt", "receipt_line_id"),)

    invoice_line_id: Mapped[str] = mapped_column(ForeignKey("purchase_invoice_lines.id"), primary_key=True)
    receipt_line_id: Mapped[str] = mapped_column(ForeignKey("goods_receipt_lines.id"))
    quantity: Mapped[int]
