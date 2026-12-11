"""Persistent supplier terms, independent of stock counts and purchase plans."""
from decimal import Decimal

from sqlalchemy import Boolean, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


class StockItem(Base):
    __tablename__ = "stock_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    code: Mapped[str] = mapped_column(String(120), unique=True)
    unit: Mapped[str | None] = mapped_column(String(20))


class DatasetStockMapping(Base):
    __tablename__ = "dataset_stock_mappings"
    __table_args__ = (UniqueConstraint("dataset_version", "stock_item_id", name="uq_dataset_stock_item"),)

    dataset_version: Mapped[int] = mapped_column(ForeignKey("dataset_versions.version"), primary_key=True)
    product: Mapped[str] = mapped_column(Text, primary_key=True)
    # Empty is reserved for an absent store. Actual store identifiers are nonempty.
    store_key: Mapped[str] = mapped_column(Text, primary_key=True)
    stock_item_id: Mapped[str] = mapped_column(ForeignKey("stock_items.id"))


class Supplier(Base):
    __tablename__ = "suppliers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    code: Mapped[str] = mapped_column(String(120), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    archived: Mapped[bool] = mapped_column(Boolean, default=False)


class SupplierItem(Base):
    __tablename__ = "supplier_items"
    __table_args__ = (UniqueConstraint("supplier_id", "supplier_sku", name="uq_supplier_sku"),
                      Index("ix_supplier_items_stock", "stock_item_id"))

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.id"))
    stock_item_id: Mapped[str] = mapped_column(ForeignKey("stock_items.id"))
    supplier_sku: Mapped[str] = mapped_column(String(120))
    unit: Mapped[str] = mapped_column(String(20))
    currency: Mapped[str] = mapped_column(String(3))
    unit_cost: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))
    pack_size: Mapped[int] = mapped_column(Integer)
    minimum_order: Mapped[int | None] = mapped_column(Integer)
    max_order: Mapped[int | None] = mapped_column(Integer)
    lead_days: Mapped[int | None] = mapped_column(Integer)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
