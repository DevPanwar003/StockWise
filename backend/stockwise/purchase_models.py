"""Stored purchase orders and append-only request evidence."""
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import JSON, Date, DateTime, ForeignKey, Index, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base, utc_now


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"
    __table_args__ = (Index("ix_purchase_order_status", "status", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    order_number: Mapped[str] = mapped_column(String(120), unique=True)
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.id"))
    supplier_snapshot: Mapped[dict] = mapped_column(JSON)
    dataset_version: Mapped[int] = mapped_column(ForeignKey("dataset_versions.version"))
    currency: Mapped[str] = mapped_column(String(3))
    status: Mapped[str] = mapped_column(String(12))
    revision: Mapped[int]
    source_plan_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class PurchaseOrderLine(Base):
    __tablename__ = "purchase_order_lines"
    __table_args__ = (UniqueConstraint("order_id", "stock_item_id", name="uq_po_stock"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("purchase_orders.id"))
    stock_item_id: Mapped[str] = mapped_column(ForeignKey("stock_items.id"))
    supplier_item_id: Mapped[str] = mapped_column(ForeignKey("supplier_items.id"))
    quantity: Mapped[int]
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(8, 2))
    promised_date: Mapped[date] = mapped_column(Date)
    terms: Mapped[dict] = mapped_column(JSON)


class PurchasingEvent(Base):
    __tablename__ = "purchasing_events"
    __table_args__ = (Index("ix_purchasing_events_order", "order_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("purchase_orders.id"))
    kind: Mapped[str] = mapped_column(String(20))
    request_key: Mapped[str] = mapped_column(String(36), unique=True)
    request_hash: Mapped[str] = mapped_column(String(64))
    response: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
