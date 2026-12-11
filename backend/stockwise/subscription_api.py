"""Authenticated subscription administration and manual billing."""

import os
from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from .access_control import record_access_in
from .db import DatasetVersion, WorkspaceDataset, timestamp, utc_now
from .entitlements import PLANS, PlanKey, active_users, effective_state, enabled_reports, lock_usage, raw_bytes, training_jobs
from .purchase_invoices import CURRENCY_SCALES
from .replenishment_api import numeric_input
from .subscription_models import ManualBill, WorkspaceSubscription


class ChangeSubscription(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=0, strict=True)
    plan: PlanKey
    state: Literal["trial", "active", "expired", "suspended"]
    valid_until: date | None = None

    @model_validator(mode="after")
    def dates(self):
        if self.state in {"trial", "active"} and (not self.valid_until or self.valid_until <= utc_now().date()):
            raise ValueError("Choose a future UTC access end date.")
        return self


class CreateBill(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference: str = Field(min_length=1, max_length=120, strict=True)
    amount: Decimal = Field(ge=0, le=Decimal("99999999999.999"), max_digits=14, decimal_places=3)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    period_start: date
    period_end: date

    validate_number = field_validator("amount", mode="before")(numeric_input)

    @model_validator(mode="after")
    def validate_record(self):
        scale = CURRENCY_SCALES.get(self.currency)
        if scale is None or self.amount != self.amount.quantize(Decimal(1).scaleb(-scale)):
            raise ValueError("Use a supported currency and its correct number of decimal places.")
        if self.period_end < self.period_start or not self.reference.strip() or not self.reference.isprintable():
            raise ValueError("Enter a printable reference and a valid billing period.")
        self.reference = self.reference.strip()
        return self


def bill_data(row):
    currency = row.currency
    return {"id": row.id, "reference": row.reference,
            "amount": format(row.amount, f".{CURRENCY_SCALES[currency]}f"),
            "currency": currency, "period_start": row.period_start, "period_end": row.period_end,
            "created_at": timestamp(row.created_at), "confirmed_at": timestamp(row.confirmed_at),
            "payment_status": "operator_confirmed" if row.confirmed_at else "unconfirmed"}


def subscription_data(row):
    if row is None:
        return {"plan": None, "state": "unassigned", "configured_state": "unassigned", "revision": 0, "valid_until": None}
    return {"plan": row.plan, "state": effective_state({"state": row.state, "valid_until": row.valid_until}),
            "configured_state": row.state, "revision": row.revision, "valid_until": row.valid_until}


def subscription_router(engine, catalog, settings):
    router = APIRouter(prefix="/api/subscription", tags=["Subscription and manual billing"])
    operator = os.getenv("STOCKWISE_OPERATIONS_SUBJECT")

    def authorized(state):
        # Until a separate catalog entitlement coordinator exists, do not sell seats
        # in workspaces whose memberships and business state live in different databases.
        return (not settings.read_only and engine.url == catalog.url and operator
                and state.role == "owner" and state.subject == operator)

    def require_operator(state):
        if not authorized(state):
            raise HTTPException(403, "Plan and billing changes require the configured single-workspace operator.")

    @router.get("")
    def status(request: Request, response: Response):
        response.headers["Cache-Control"] = "no-store"
        state = request.state
        with Session(engine) as session:
            row = session.get(WorkspaceSubscription, state.tenant_id)
            version = session.scalar(select(WorkspaceDataset.active_version))
            dataset = session.get(DatasetVersion, version) if version is not None else None
            report = (dataset.report or {}) if dataset else {}
            billing = session.scalars(select(ManualBill).where(ManualBill.tenant_id == state.tenant_id)
                                      .order_by(ManualBill.created_at.desc(), ManualBill.id).limit(25)).all()
            data = subscription_data(row)
            limits = PLANS[row.plan].model_dump() if row else None
            if limits:
                limits["storage_bytes"] = min(limits["storage_bytes"], settings.limits.dataset_bytes)
        with catalog.connect() as connection:
            users = active_users(connection, state.tenant_id)
        with Session(engine) as session:
            usage = {"users": users, "stores": report.get("stores"), "products": report.get("products"),
                     "dataset_rows": report.get("row_count"), "training_jobs": training_jobs(session),
                     "storage_bytes": raw_bytes(session), "scheduled_reports": enabled_reports(session)}
        return {"subscription": data, "usage": usage, "limits": limits, "can_manage": bool(authorized(state)),
                "plans": list(PLANS), "billing": [bill_data(entry) for entry in billing] if state.role == "owner" else []}

    @router.put("")
    def change(body: ChangeSubscription, request: Request):
        state = request.state
        require_operator(state)
        with Session(engine) as session, session.begin():
            lock_usage(session)
            row = session.get(WorkspaceSubscription, state.tenant_id)
            prior = subscription_data(row)
            if prior["revision"] != body.expected_revision:
                raise HTTPException(409, "The subscription changed. Refresh before saving.")
            if row and (row.plan, row.state, row.valid_until) == (body.plan, body.state, body.valid_until):
                return prior
            if row is None:
                row = WorkspaceSubscription(tenant_id=state.tenant_id)
                session.add(row)
            row.plan, row.state, row.valid_until = body.plan, body.state, body.valid_until
            row.revision = prior["revision"] + 1
            record_access_in(session.connection(), state,
                f"subscription {prior['plan']}/{prior['configured_state']}/{prior['valid_until']} to "
                f"{row.plan}/{row.state}/{row.valid_until} rev {row.revision}")
            return subscription_data(row)

    @router.post("/billing", status_code=201)
    def record(body: CreateBill, request: Request, response: Response):
        state = request.state
        require_operator(state)
        with Session(engine) as session, session.begin():
            lock_usage(session)
            row = session.scalar(select(ManualBill).where(
                ManualBill.tenant_id == state.tenant_id, ManualBill.reference == body.reference))
            if row:
                if any(getattr(row, key) != value for key, value in body.model_dump().items()):
                    raise HTTPException(409, "This billing reference already belongs to a different record.")
                response.status_code = 200
            else:
                row = ManualBill(id=str(uuid4()), tenant_id=state.tenant_id, created_at=utc_now(), **body.model_dump())
                session.add(row)
                record_access_in(session.connection(), state, f"manual billing recorded {row.id}")
            return bill_data(row)

    @router.put("/billing/{bill_id}/confirm")
    def confirm(bill_id: UUID, request: Request):
        state = request.state
        require_operator(state)
        with Session(engine) as session, session.begin():
            lock_usage(session)
            row = session.scalar(select(ManualBill).where(ManualBill.id == str(bill_id), ManualBill.tenant_id == state.tenant_id))
            if row is None:
                raise HTTPException(404, "Billing record is unavailable.")
            if row.confirmed_at is None:
                row.confirmed_at, row.confirmed_by = utc_now(), state.subject
                record_access_in(session.connection(), state, f"manual payment confirmed {row.id}")
            return bill_data(row)

    return router
