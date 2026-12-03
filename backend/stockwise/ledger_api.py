"""Explicit ledger staging, external events and reconciled cutover."""
import re
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta, timezone
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field, StrictBool, field_validator
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .db import WorkspaceDataset, timestamp, utc_now
from .demand_api import get_active
from .inventory_snapshots import active_snapshot
from .inventory_timeline import MAX_EVIDENCE_UNITS, valid_units
from .ledger import ledger_balance, opening_day, stock_item_lock, validate_movements
from .ledger_models import InventoryReconciliation, LedgerAccount
from .purchase_orders import Input
from .receipt_models import InventoryMovement
from .replenishment import ORDER_LIMIT
from .replenishment_export import digest
from .supplier_models import DatasetStockMapping

Reference = Annotated[str, Field(min_length=1, max_length=240)]


def calendar_date(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("Use an ISO calendar date (YYYY-MM-DD).")
    return value


class Scope(Input):
    version: Annotated[int, Field(strict=True, ge=1)]
    product: str = Field(min_length=1, max_length=4096)
    store: str | None = Field(None, min_length=1, max_length=4096)


class Opening(Scope):
    snapshot_id: UUID
    cutoff_at: datetime

    @field_validator("cutoff_at", mode="before")
    @classmethod
    def timestamp_string(cls, value):
        if not isinstance(value, str) or "T" not in value:
            raise ValueError("Use an ISO UTC cutoff timestamp.")
        return value

    @field_validator("cutoff_at")
    @classmethod
    def utc_midnight(cls, value):
        if value.utcoffset() != timedelta(0) or value.time() != time.min or value > utc_now():
            raise ValueError("Use a UTC midnight cutoff on or before today.")
        return value


class Movement(Scope):
    source_reference: Reference
    kind: Literal["sale", "return", "adjustment", "correction"]
    effective_date: date
    quantity_delta: Annotated[int, Field(strict=True, ge=-ORDER_LIMIT, le=ORDER_LIMIT)]
    reverses_id: UUID | None = None

    validate_date = field_validator("effective_date", mode="before")(calendar_date)

    @field_validator("source_reference")
    @classmethod
    def nonblank(cls, value):
        if not value.strip() or value.strip() != value:
            raise ValueError("Enter a stable external evidence reference without surrounding whitespace.")
        return value


class Reconcile(Scope):
    request_id: UUID
    verified_through: date
    counted_units: Annotated[int, Field(strict=True, ge=0, le=MAX_EVIDENCE_UNITS)]
    evidence_reference: Reference
    complete_external_movements: StrictBool
    confirm: StrictBool

    validate_date = field_validator("verified_through", mode="before")(calendar_date)


def identity(session, body):
    mapping = session.get(DatasetStockMapping, (body.version, body.product, body.store or ""))
    if mapping is None:
        raise HTTPException(404, "Map the exact product and store to a stock item first.")
    return mapping.stock_item_id


def account_data(account, session):
    return {"enabled": account.enabled, "stock_item_id": account.stock_item_id, "opening_snapshot_id": account.opening_snapshot_id,
            "opening_units": account.opening_units, "cutoff_at": timestamp(account.cutoff_at), "revision": account.revision,
            "verified_through": account.verified_through.isoformat() if account.verified_through else None,
            "journal_units": ledger_balance(session, account, utc_now().date())}


def movement_data(movement):
    return {"id": movement.id, "kind": movement.kind, "source_reference": movement.source_reference,
            "effective_date": movement.effective_date.isoformat(), "quantity_delta": movement.quantity_delta,
            "reverses_id": movement.reverses_id, "recorded_at": timestamp(movement.recorded_at)}


def reconciliation_data(row):
    return {"stock_item_id": row.stock_item_id, "verified_through": row.verified_through.isoformat(),
            "counted_units": row.counted_units, "evidence_reference": row.evidence_reference,
            "recorded_at": timestamp(row.created_at)}


@contextmanager
def write_ledger(engine, body):
    try:
        with Session(engine) as session:
            if engine.dialect.name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            session.execute(update(WorkspaceDataset).where(WorkspaceDataset.id == 1)
                            .values(active_version=WorkspaceDataset.active_version))
            get_active(engine, body.version, reader=session)
            key = identity(session, body)
            stock_item_lock(session, key)
            yield session, key
            session.commit()
    except IntegrityError as error:
        raise HTTPException(409, "A concurrent or duplicate ledger write prevented this operation.") from error


def ledger_router(engine, read_only):
    def private():
        if read_only:
            raise HTTPException(403, "Inventory ledger administration is unavailable in the public demo.")

    router = APIRouter(prefix="/api/inventory-ledger", tags=["Inventory ledger"], dependencies=[Depends(private)])

    @router.get("")
    def inspect(version: Annotated[int, Query(ge=1)], product: Annotated[str, Query(min_length=1, max_length=4096)],
                store: Annotated[str | None, Query(min_length=1, max_length=4096)] = None):
        scope = Scope(version=version, product=product, store=store)
        with Session(engine) as session:
            get_active(engine, version, reader=session)
            key = identity(session, scope)
            account = session.get(LedgerAccount, key)
            movements = session.scalars(select(InventoryMovement).where(InventoryMovement.stock_item_id == key)
                .order_by(InventoryMovement.effective_date.desc(), InventoryMovement.recorded_at.desc(), InventoryMovement.id).limit(50))
            history = session.scalars(select(InventoryReconciliation).where(InventoryReconciliation.stock_item_id == key)
                .order_by(InventoryReconciliation.created_at.desc(), InventoryReconciliation.request_id).limit(20))
            snapshot = active_snapshot(engine, version, reader=session)
            return {"account": account_data(account, session) if account else None,
                    "active_snapshot": {"id": snapshot.id, "date": snapshot.snapshot_date, "source": snapshot.source} if snapshot else None,
                    "movements": [movement_data(row) for row in movements], "reconciliations": [reconciliation_data(row) for row in history]}

    @router.post("/open", status_code=201)
    def open_account(body: Opening):
        with write_ledger(engine, body) as (session, key):
            account = session.get(LedgerAccount, key)
            if account:
                if account.opening_snapshot_id == str(body.snapshot_id) and opening_day(account) == body.cutoff_at.date():
                    return account_data(account, session)
                raise HTTPException(409, "A ledger opening already exists and cannot be replaced.")
            snapshot = active_snapshot(engine, body.version, reader=session)
            previous = body.cutoff_at.date()
            if (previous == date.min or snapshot is None or str(body.snapshot_id) != snapshot.id or
                    snapshot.source == "simulated" or snapshot.snapshot_date != (previous - timedelta(days=1)).isoformat()):
                raise HTTPException(422, "Choose the active observed closing snapshot dated one day before the cutoff.")
            counted = next((row["units"] for row in snapshot.payload["rows"]
                            if (row["product"], row["store"]) == (body.product, body.store)), None)
            if not valid_units(counted) or int(counted) != counted:
                raise HTTPException(422, "Opening stock requires a nonnegative whole-unit observed count.")
            account = LedgerAccount(stock_item_id=key, opening_snapshot_id=snapshot.id, opening_units=int(counted),
                                    cutoff_at=body.cutoff_at.astimezone(timezone.utc), enabled=False, revision=1)
            ledger_balance(session, account, utc_now().date())
            session.add(account)
            return account_data(account, session)

    @router.post("/movements", status_code=201)
    def record(body: Movement):
        with write_ledger(engine, body) as (session, key):
            fingerprint = digest(body.model_dump(mode="json"))
            existing = session.scalar(select(InventoryMovement).where(
                InventoryMovement.stock_item_id == key, InventoryMovement.source_reference == body.source_reference))
            if existing:
                if existing.request_hash != fingerprint:
                    raise HTTPException(409, "This source reference was already used with another payload.")
                return movement_data(existing)
            if session.get(LedgerAccount, key) is None:
                raise HTTPException(409, "Stage a reconciled opening before entering external movements.")
            if not body.quantity_delta or (body.kind == "sale" and body.quantity_delta >= 0) or (
                body.kind == "return" and body.quantity_delta <= 0
            ):
                raise HTTPException(422, "Sales require negative units, returns positive units, and adjustments nonzero units.")
            origin_id = str(body.reverses_id) if body.reverses_id else None
            if body.kind == "correction":
                origin = session.get(InventoryMovement, origin_id) if origin_id else None
                if (not origin or origin.stock_item_id != key or origin.receipt_line_id or origin.reverses_id or
                        origin.quantity_delta != -body.quantity_delta or body.effective_date < origin.effective_date):
                    raise HTTPException(422, "Reverse one original external movement in full on or after its effective date.")
            elif origin_id:
                raise HTTPException(422, "Only a correction may reference a reversal.")
            validate_movements(session, body.effective_date, {key: body.quantity_delta})
            move = InventoryMovement(id=str(uuid4()), stock_item_id=key, kind=body.kind, source_reference=body.source_reference,
                                     request_hash=fingerprint, quantity_delta=body.quantity_delta,
                                     effective_date=body.effective_date, reverses_id=origin_id)
            session.add(move)
            session.flush()
            return movement_data(move)

    @router.post("/reconcile")
    def reconcile(body: Reconcile):
        with write_ledger(engine, body) as (session, key):
            fingerprint = digest(body.model_dump(mode="json"))
            audit = session.get(InventoryReconciliation, str(body.request_id))
            if audit:
                if audit.request_hash != fingerprint:
                    raise HTTPException(409, "This reconciliation ID was already used with different evidence.")
                return reconciliation_data(audit)
            account = session.get(LedgerAccount, key)
            if account is None:
                raise HTTPException(409, "Stage an opening count first.")
            if not body.confirm or not body.complete_external_movements or not body.evidence_reference.strip():
                raise HTTPException(422, "Confirm the cutover and reference complete external sales, return and adjustment evidence.")
            through = body.verified_through
            if not opening_day(account) <= through <= utc_now().date() or (
                account.verified_through is not None and through < account.verified_through
            ):
                raise HTTPException(422, "Choose a current or later coverage date within the ledger window.")
            if ledger_balance(session, account, through) != body.counted_units:
                raise HTTPException(409, "Counted stock differs from the journal. Resolve the difference before certifying it.")
            account.enabled = True
            account.verified_through = through
            account.revision += 1
            audit = InventoryReconciliation(request_id=str(body.request_id), stock_item_id=key, request_hash=fingerprint,
                verified_through=through, counted_units=body.counted_units, evidence_reference=body.evidence_reference.strip())
            session.add(audit)
            session.flush()
            return reconciliation_data(audit)

    return router
