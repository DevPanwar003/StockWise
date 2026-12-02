"""Receipt documents and non-authoritative inventory movement journal."""
from datetime import date, datetime

from sqlalchemy import Date, DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base, utc_now


class GoodsReceipt(Base):
    __tablename__ = "goods_receipts"
    __table_args__ = (UniqueConstraint("supplier_id", "delivery_reference", name="uq_supplier_delivery_reference"),
                      Index("ix_goods_receipts_order", "order_id"))

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("purchase_orders.id"))
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.id"))
    delivery_reference: Mapped[str] = mapped_column(String(120))
    actual_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10))
    revision: Mapped[int]
    corrects_id: Mapped[str | None] = mapped_column(ForeignKey("goods_receipts.id"))
    reason: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GoodsReceiptLine(Base):
    __tablename__ = "goods_receipt_lines"
    __table_args__ = (UniqueConstraint("receipt_id", "order_line_id", name="uq_receipt_order_line"),
                      Index("ix_goods_receipt_lines_order", "order_line_id"))

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    receipt_id: Mapped[str] = mapped_column(ForeignKey("goods_receipts.id"))
    order_line_id: Mapped[str] = mapped_column(ForeignKey("purchase_order_lines.id"))
    quantity: Mapped[int]


class InventoryMovement(Base):
    __tablename__ = "inventory_movements"
    __table_args__ = (Index("ix_movements_stock_date", "stock_item_id", "effective_date"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    receipt_line_id: Mapped[str] = mapped_column(ForeignKey("goods_receipt_lines.id"), unique=True)
    stock_item_id: Mapped[str] = mapped_column(ForeignKey("stock_items.id"))
    quantity_delta: Mapped[int]
    effective_date: Mapped[date] = mapped_column(Date)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
