"""Read operational evidence and explicitly link approved purchase outcomes."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from .decision_outcomes import get_decision, link_purchase, outcome
from .decision_service import write
from .operational_history import Scope, forecast_observations, summary, timeline
from .outcome_models import DecisionOutcomeLink
from .replenishment_api import evidence_reader
from .replenishment_export import csv_cell

COLUMNS = ("at", "category", "state", "description", "product", "store", "version", "id", "reference")


class LinkPurchase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_number: str = Field(min_length=1, max_length=120)
    reason: str = Field(min_length=1, max_length=500)


def operational_router(engine, read_only):
    def private():
        if read_only:
            raise HTTPException(403, "Operational history is unavailable in the public demo.")

    router = APIRouter(prefix="/api/operations", tags=["Operational History"], dependencies=[Depends(private)])

    @router.get("")
    def history(scope: Annotated[Scope, Query()]):
        offset = scope.offset
        with evidence_reader(engine) as session:
            rows = timeline(session, scope, offset, 51)
            return {"scope": scope, "rows": rows[:50], "next_offset": offset + 50 if len(rows) > 50 else None,
                    "summary": summary(session, scope), "forecast": forecast_observations(session, scope)}

    @router.get("/csv")
    def export(scope: Annotated[Scope, Query()]):
        with evidence_reader(engine) as session:
            rows = timeline(session, scope, 0, 1001)
        if len(rows) > 1000:
            raise HTTPException(422, "Narrow the filters to export at most 1,000 events.")
        lines = [COLUMNS, *[tuple(row[key] for key in COLUMNS) for row in rows]]
        body = "\r\n".join(",".join(csv_cell(value) for value in line) for line in lines) + "\r\n"
        return Response(body, media_type="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="stockwise-operational-history.csv"'})

    @router.get("/outcomes/{decision_id}")
    def evidence(decision_id: UUID):
        identifier = str(decision_id)
        with evidence_reader(engine) as session:
            return outcome(session, get_decision(session, identifier), session.get(DecisionOutcomeLink, identifier))

    @router.post("/outcomes/{decision_id}")
    def link(decision_id: UUID, body: LinkPurchase):
        identifier = str(decision_id)
        reason = body.reason.strip()
        if not reason or not body.order_number.strip():
            raise HTTPException(422, "Enter the exact order number and a reason for the link.")

        def operation(session):
            linked = link_purchase(session, identifier, body.order_number, reason)
            return outcome(session, get_decision(session, identifier), linked)

        return write(engine, operation)

    return router
