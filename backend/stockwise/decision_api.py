"""Review-only decision proposals and evidence-checked approvals."""
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from .db import timestamp, utc_now
from .demand_api import get_active
from .decision_evidence import candidate
from .decision_models import Decision, DecisionEvent
from .decision_service import TTL, expired, record, render, replay, write
from .replenishment_api import evidence_reader
from .replenishment_export import digest

Kind = Literal["purchase", "transfer", "supplier", "excess_stock", "model_review"]
State = Literal["pending", "approved", "rejected", "expired", "superseded"]


class Scope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Kind
    product: str = Field(min_length=1, max_length=4096)
    store: str | None = Field(None, min_length=1, max_length=4096)
    destination_store: str | None = Field(None, min_length=1, max_length=4096)

    @model_validator(mode="after")
    def exact_transfer(self):
        if self.kind == "transfer":
            if self.store is None or self.destination_store is None or self.store == self.destination_store:
                raise ValueError("Select distinct exact donor and destination stores.")
        elif self.destination_store is not None:
            raise ValueError("Destination store applies to transfers.")
        return self


class Create(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: Scope
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    request_key: UUID


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    status: Literal["approved", "rejected"]
    reason: str = Field(min_length=1, max_length=500)
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    request_key: UUID


def decision_router(engine, processed, artifacts, read_only):
    def private():
        if read_only:
            raise HTTPException(403, "The Decision Center is unavailable in the public demo.")

    router = APIRouter(prefix="/api/decisions", tags=["Decision Center"], dependencies=[Depends(private)])

    def evidence(session, scope, now):
        return candidate(session, engine, processed, artifacts, scope, now)

    @router.post("/preview")
    def preview(body: Scope, version: int | None = Query(None, ge=1)):
        with evidence_reader(engine) as session:
            if version is not None:
                get_active(engine, version, reader=session)
            found = evidence(session, body, utc_now())
        if found is None:
            raise HTTPException(422, "No current qualifying evidence matches the exact proposal scope.")
        return found

    @router.post("", status_code=201)
    def create(body: Create):
        key = str(body.request_key)
        fingerprint = digest(["create", body.scope.model_dump(), body.revision])

        def persist(session):
            if prior := replay(session, key, fingerprint):
                return prior
            now = utc_now()
            found = evidence(session, body.scope, now)
            if found is None or found["revision"] != body.revision:
                raise HTTPException(409, "Evidence changed. Preview the proposal again.")
            identity = digest(body.scope.model_dump())
            identical = select(Decision.id).where(Decision.identity == identity, Decision.revision == body.revision)
            if session.scalar(identical):
                raise HTTPException(409, "A decision already exists for this proposal and evidence revision.")
            existing = session.scalars(select(Decision).where(Decision.identity == identity, Decision.status == "pending"))
            for row in existing:
                if expired(row, now):
                    record(session, row, "expired", row.expires_at, "Review window elapsed.")
                else:
                    record(session, row, "superseded", now, "A proposal with updated evidence replaced this one.")
            data = found["evidence"]
            row = Decision(id=str(uuid4()), identity=identity, revision=body.revision, version=data["version"],
                           product=body.scope.product, store=body.scope.store, kind=body.scope.kind,
                           evidence={**data, "monitoring_run": found["monitoring_run"]},
                           created_at=now, expires_at=now + TTL)
            session.add(row)
            row.status = "pending"
            session.flush()
            return record(session, row, "pending", now, "Proposal submitted for review.", key, fingerprint)

        return write(engine, persist)

    @router.get("")
    def inbox(status: State | None = None, kind: Kind | None = None,
              product: str | None = Query(None, max_length=4096), store: str | None = Query(None, max_length=4096),
              offset: int = Query(0, ge=0, le=100_000)):
        now = utc_now()
        query = select(Decision)
        if status == "expired":
            query = query.where(or_(Decision.status == "expired",
                                    and_(Decision.status == "pending", Decision.expires_at <= now)))
        elif status:
            query = query.where(Decision.status == status)
            if status == "pending":
                query = query.where(Decision.expires_at > now)
        for name, value in (("kind", kind), ("product", product), ("store", store)):
            if value is not None:
                query = query.where(getattr(Decision, name) == value)
        with Session(engine) as session:
            rows = list(session.scalars(query.order_by(Decision.created_at.desc(), Decision.id).offset(offset).limit(51)))
            return {"rows": [render(row, now) for row in rows[:50]], "next_offset": offset + 50 if len(rows) > 50 else None}

    @router.get("/{identifier}")
    def details(identifier: UUID):
        with Session(engine) as session:
            row = session.get(Decision, str(identifier))
            if row is None:
                raise HTTPException(404, "Decision not found.")
            events = session.scalars(select(DecisionEvent).where(DecisionEvent.decision_id == row.id).order_by(DecisionEvent.id))
            history = [{"status": item.status, "timestamp": timestamp(item.created_at), "reason": item.reason} for item in events]
            now = utc_now()
            if expired(row, now):
                history.append({"status": "expired", "timestamp": timestamp(row.expires_at), "reason": "Review window elapsed."})
            return {**render(row, now), "history": history}

    @router.post("/{identifier}/review")
    def review(identifier: UUID, body: Review):
        key = str(body.request_key)
        fingerprint = digest(["review", str(identifier), body.status, body.reason, body.revision])

        def decide(session):
            if prior := replay(session, key, fingerprint):
                return prior
            row = session.get(Decision, str(identifier))
            if row is None:
                raise HTTPException(404, "Decision not found.")
            if row.status != "pending" or row.revision != body.revision:
                raise HTTPException(409, "This decision is closed or the displayed revision is outdated.")
            now = utc_now()
            if expired(row, now):
                return record(session, row, "expired", row.expires_at, "Review window elapsed.", key, fingerprint)
            if body.status == "approved":
                saved = {name: value for name, value in row.evidence.items() if name != "monitoring_run"}
                if digest(saved) != row.revision:
                    return record(session, row, "superseded", now, "Stored evidence failed revision verification.", key, fingerprint)
                fresh = evidence(session, Scope(**saved["scope"]), now)
                if fresh is None or fresh["revision"] != row.revision:
                    return record(session, row, "superseded", now, "Current evidence no longer matches the proposal.", key, fingerprint)
            return record(session, row, body.status, now, body.reason, key, fingerprint)

        payload = write(engine, decide)
        if payload["status"] != body.status:
            return JSONResponse(status_code=409, content={"detail": "Review blocked. This proposal is " + payload["status"] + ".",
                                                          "decision": payload})
        return payload

    return router
