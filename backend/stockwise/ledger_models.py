from datetime import date, datetime

from sqlalchemy import BigInteger, CheckConstraint, Date, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base, utc_now


class LedgerAccount(Base):
    __tablename__ = "inventory_ledger_accounts"
    __table_args__ = (CheckConstraint("opening_units BETWEEN 0 AND 9007199254740991 AND revision > 0",
                                      name="ck_ledger_opening"),)

    stock_item_id: Mapped[str] = mapped_column(ForeignKey("stock_items.id"), primary_key=True)
    opening_snapshot_id: Mapped[str] = mapped_column(ForeignKey("inventory_snapshots.id"))
    opening_units: Mapped[int] = mapped_column(BigInteger)
    cutoff_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    enabled: Mapped[bool] = mapped_column(default=False)
    verified_through: Mapped[date | None] = mapped_column(Date)
    revision: Mapped[int] = mapped_column(default=1)


class InventoryReconciliation(Base):
    __tablename__ = "inventory_reconciliations"

    request_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    stock_item_id: Mapped[str] = mapped_column(ForeignKey("inventory_ledger_accounts.stock_item_id"))
    request_hash: Mapped[str] = mapped_column(String(64))
    verified_through: Mapped[date] = mapped_column(Date)
    counted_units: Mapped[int] = mapped_column(BigInteger)
    evidence_reference: Mapped[str] = mapped_column(String(240))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
