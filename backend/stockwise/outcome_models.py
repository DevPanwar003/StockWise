"""Immutable links from approved intentions to issued purchase evidence."""
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


class DecisionOutcomeLink(Base):
    __tablename__ = "decision_outcome_links"

    decision_id: Mapped[str] = mapped_column(ForeignKey("decisions.id"), primary_key=True)
    order_line_id: Mapped[str] = mapped_column(ForeignKey("purchase_order_lines.id"), unique=True)
    issuance_id: Mapped[str] = mapped_column(ForeignKey("purchasing_events.id"))
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str] = mapped_column(Text)
