"""Durable subscription and invoice-free manual payment records."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, DateTime, ForeignKey, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


class WorkspaceSubscription(Base):
    __tablename__ = "workspace_subscriptions"

    tenant_id: Mapped[str] = mapped_column(ForeignKey("workspace_identity.tenant_id"), primary_key=True)
    plan: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(12))
    valid_until: Mapped[date | None] = mapped_column(Date)
    revision: Mapped[int] = mapped_column(Integer)


class ManualBill(Base):
    __tablename__ = "manual_billing_records"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("workspace_identity.tenant_id"))
    reference: Mapped[str] = mapped_column(String(120))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    currency: Mapped[str] = mapped_column(String(3))
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed_by: Mapped[str | None] = mapped_column(String(255))
