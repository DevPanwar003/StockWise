"""Immutable generated business report snapshots."""
from datetime import date, datetime

from sqlalchemy import JSON, Date, DateTime, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


class ReportSnapshot(Base):
    __tablename__ = "report_snapshots"
    __table_args__ = (Index("ix_report_cadence_period", "cadence", "period_end"),)

    run_id: Mapped[int] = mapped_column(ForeignKey("monitoring_runs.id"), primary_key=True)
    cadence: Mapped[str] = mapped_column(String(8))
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    scheduled_key: Mapped[str | None] = mapped_column(String(64), unique=True)
    payload: Mapped[dict] = mapped_column(JSON)
