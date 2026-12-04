"""Operator alert inbox and explicitly triggered evaluation."""
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import case, func, select, update
from sqlalchemy.orm import Session

from .alert_engine import ACTIONS, ACTIVE, MODULES, SEVERITY, AlertRules, append_event, evaluate
from .alert_models import Alert, AlertEvent
from .command_center import DashboardRequest, dashboard_report
from .db import WorkspaceDataset, timestamp, utc_now

State = Literal["open", "acknowledged", "resolved", "dismissed"]
Severity = Literal["critical", "high", "medium", "low"]


class Evaluation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product: str | None = Field(None, min_length=1, max_length=4096)
    store: str | None = Field(None, min_length=1, max_length=4096)
    rules: AlertRules = Field(default_factory=AlertRules)


class Transition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["acknowledged", "resolved", "dismissed"]
    reason: str = Field(min_length=1, max_length=500)


def lock_workspace(session):
    session.execute(update(WorkspaceDataset).where(WorkspaceDataset.id == 1)
                    .values(active_version=WorkspaceDataset.active_version))


def render(alert):
    return {"id": alert.id, "dataset_version": alert.dataset_version,
            "product": alert.product, "store": alert.store, "category": alert.category,
            "severity": alert.severity, "status": alert.status, "occurrence": alert.occurrence,
            "opened_at": timestamp(alert.opened_at), "last_seen": timestamp(alert.last_seen),
            "cleared_at": timestamp(alert.cleared_at), "evidence": alert.evidence,
            "action": ACTIONS[alert.category], "module": MODULES[alert.category]}


def summary(session, version, product, store):
    query = select(Alert).where(Alert.dataset_version == version, Alert.status.in_(ACTIVE))
    if product is not None:
        query = query.where(Alert.product == product)
    if store is not None:
        query = query.where(Alert.store == store)
    scoped = query.with_only_columns(Alert.id, Alert.severity).subquery()
    counts = dict(session.execute(select(scoped.c.severity, func.count()).group_by(scoped.c.severity)).all())
    rank = case({name: index for index, name in enumerate(SEVERITY)}, value=Alert.severity)
    rows = session.scalars(query.order_by(rank, Alert.last_seen.desc(), Alert.id).limit(5))
    return {"counts": {severity: counts.get(severity, 0) for severity in SEVERITY},
            "priority": [render(row) for row in rows]}


def alert_router(engine, processed, artifacts, read_only):
    def private():
        if read_only:
            raise HTTPException(403, "The alert inbox is unavailable in the public demo.")

    router = APIRouter(prefix="/api/alerts", tags=["Alerts"], dependencies=[Depends(private)])

    @router.get("")
    def inbox(response: Response, severity: Severity | None = None, status: State | None = None,
              category: str | None = Query(None, max_length=32), product: str | None = Query(None, max_length=4096),
              store: str | None = Query(None, max_length=4096), offset: int = Query(0, ge=0, le=100_000)):
        response.headers["Cache-Control"] = "no-store"
        query = select(Alert)
        for name, value in (("severity", severity), ("status", status), ("category", category),
                            ("product", product), ("store", store)):
            if value is not None:
                query = query.where(getattr(Alert, name) == value)
        rank = case({name: index for index, name in enumerate(SEVERITY)}, value=Alert.severity)
        with Session(engine) as session:
            records = list(session.scalars(query.order_by(rank, Alert.last_seen.desc(), Alert.id).offset(offset).limit(51)))
            return {"rows": [render(row) for row in records[:50]], "next_offset": offset + 50 if len(records) > 50 else None}

    @router.post("/evaluate")
    def run(body: Evaluation):
        with Session(engine) as session, session.begin():
            lock_workspace(session)
            report = dashboard_report(DashboardRequest(product=body.product, store=body.store),
                                      session, engine, processed, artifacts, False, True)
            if report.get("limited"):
                raise HTTPException(422, "Narrow the exact scope before evaluating alerts.")
            if not report["dataset"]:
                raise HTTPException(409, "Activate a dataset before evaluating alerts.")
            return evaluate(session, report["dataset"]["version"], report.get("rows", []), body.rules, utc_now())

    @router.get("/{identifier}")
    def details(identifier: UUID, response: Response):
        response.headers["Cache-Control"] = "no-store"
        with Session(engine) as session:
            alert = session.get(Alert, str(identifier))
            if alert is None:
                raise HTTPException(404, "Alert not found.")
            events = session.scalars(select(AlertEvent).where(AlertEvent.alert_id == alert.id).order_by(AlertEvent.id))
            return {**render(alert), "history": [
                {"prior": row.prior, "state": row.state, "actor": row.actor, "reason": row.reason,
                 "evidence": row.evidence, "timestamp": timestamp(row.created_at)} for row in events]}

    @router.post("/{identifier}/transition")
    def transition(identifier: UUID, body: Transition):
        if not body.reason.strip():
            raise HTTPException(422, "Enter a reason for the transition.")
        with Session(engine) as session, session.begin():
            lock_workspace(session)
            alert = session.get(Alert, str(identifier))
            if alert is None:
                raise HTTPException(404, "Alert not found.")
            if alert.status == body.status:
                return render(alert)
            if alert.status not in ACTIVE:
                raise HTTPException(409, "This occurrence is already closed.")
            prior = alert.status
            alert.status = body.status
            append_event(session, alert, prior, "local operator", body.reason.strip(), alert.evidence, utc_now())
            return render(alert)

    return router
