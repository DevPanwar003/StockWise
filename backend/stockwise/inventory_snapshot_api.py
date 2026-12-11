"""Review inventory drafts and explicitly switch the active snapshot."""
from datetime import date
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field, StrictStr
from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session

from .artifact_paths import uuid_path
from .csv_data import DataError
from .db import ActiveInventory, InventorySnapshot, WorkspaceDataset
from .demand_api import get_active, load_index
from .feature_api import feature_index
from .inventory_snapshots import MAX_CHARS, MAX_ROWS, active_snapshot, demo_rows, preview_csv, read_csv, snapshot_summary, validate_rows


class CsvInput(BaseModel):
    csv: str = Field(min_length=1, max_length=MAX_CHARS)


class SnapshotInput(BaseModel):
    version: int = Field(ge=1)
    snapshot_date: date | None = None


class CsvDraft(SnapshotInput, CsvInput):
    source: Literal["uploaded"]
    name: str | None = Field(None, max_length=160)
    incremental_base: UUID | None = None
    mapping: dict[StrictStr, StrictStr] = Field(max_length=6)


Identifier = Annotated[str, Field(max_length=4096)]
Value = Annotated[str, Field(max_length=128)] | float | None


class ManualRow(BaseModel):
    product: Identifier
    store: Identifier | None = None
    units: Value = None
    inbound: Value = None
    arrival: str | None = Field(None, max_length=10)


class ManualDraft(SnapshotInput):
    source: Literal["manual"]
    rows: list[ManualRow] = Field(min_length=1, max_length=MAX_ROWS)


class DemoDraft(SnapshotInput):
    source: Literal["simulated"]


Draft = Annotated[CsvDraft | ManualDraft | DemoDraft, Field(discriminator="source")]


class Selection(BaseModel):
    version: int = Field(ge=1)
    snapshot_id: UUID | None
    expected_snapshot_id: UUID | None
    confirmed: Literal[True]


def inventory_snapshot_router(engine: Engine, processed: Path, read_only: bool = False) -> APIRouter:
    router = APIRouter(prefix="/api/inventory-snapshots", tags=["Inventory snapshots"])

    def index_for(dataset):
        load_index(dataset, processed)
        return feature_index(uuid_path(processed, dataset.report_id, ".jsonl"))

    @router.get("")
    def catalog(offset: int = 0):
        if not 0 <= offset <= 100_000:
            raise HTTPException(422, "Invalid snapshot history offset.")
        dataset = get_active(engine)
        if dataset is None:
            return {"dataset": None, "active": None, "history": [], "next_offset": None, "series": []}
        index = index_for(dataset)
        active = active_snapshot(engine, dataset.version)
        history = []
        keys = []
        if not read_only:
            with Session(engine) as session:
                history = list(session.scalars(select(InventorySnapshot).where(
                    InventorySnapshot.dataset_version == dataset.version,
                ).order_by(InventorySnapshot.created_at.desc(), InventorySnapshot.id).offset(offset).limit(51)))
            keys = sorted(index.series, key=lambda key: (key[0], key[1] or ""))
        return {
            "dataset": {"version": dataset.version, "as_of": index.latest.isoformat(),
                        "store_required": "store_id" in dataset.mapping},
            "active": snapshot_summary(active) if active else None,
            "history": [snapshot_summary(row) for row in history[:50]],
            "next_offset": offset + 50 if len(history) > 50 else None,
            "series": [{"product": product, "store": store} for product, store in keys[:MAX_ROWS]],
        }

    @router.post("/preview")
    def preview(body: CsvInput):
        try:
            return preview_csv(body.csv)
        except DataError as error:
            raise HTTPException(422, str(error)) from error

    @router.post("", status_code=201)
    def save(body: Draft, response: Response):
        dataset = get_active(engine, body.version)
        index = index_for(dataset)
        day = body.snapshot_date or index.latest
        store_required = "store_id" in dataset.mapping
        incremental = body.incremental_base if isinstance(body, CsvDraft) else None
        if incremental:
            with Session(engine) as session:
                base = session.get(InventorySnapshot, str(incremental))
            if base is None or base.dataset_version != dataset.version or base.source == "simulated":
                raise HTTPException(409, "Choose a recorded inventory snapshot for the active sales version.")
            if body.snapshot_date and body.snapshot_date.isoformat() != base.snapshot_date:
                raise HTTPException(422, "Incremental rows must use the base snapshot date. For a later count, upload a full snapshot.")
            day = date.fromisoformat(base.snapshot_date)
        try:
            if isinstance(body, CsvDraft):
                rows = read_csv(body.csv, body.mapping, store_required)
            elif isinstance(body, ManualDraft):
                rows = [row.model_dump() for row in body.rows]
            else:
                day = index.latest
                rows = demo_rows(index)
            payload = validate_rows(rows, index, day, store_required)
        except DataError as error:
            raise HTTPException(422, str(error)) from error
        if incremental:
            report = payload["report"]
            if report["unmatched_pairs"]:
                report["errors"] += 1
                report["issues"].append({"record": None, "severity": "error", "code": "incremental_unmatched",
                    "message": "Resolve every unmatched product-store pair before applying an increment."})
            if not report["errors"]:
                merged = {(row["product"], row["store"]): row for row in base.payload["rows"]}
                merged.update({(row["product"], row["store"]): row for row in payload["rows"]})
                if len(merged) > MAX_ROWS:
                    raise HTTPException(422, "The reconciled snapshot would exceed the inventory row limit.")
                payload = validate_rows(list(merged.values()), index, day, store_required)
            payload["incremental_base"] = str(incremental)
            payload["incremental_rows"] = len(rows)
        if isinstance(body, CsvDraft):
            payload.update(mapping=body.mapping, name=body.name)
        snapshot = InventorySnapshot(id=str(uuid4()), dataset_version=dataset.version, source=body.source,
                                     snapshot_date=day.isoformat(), payload=payload)
        with Session(engine) as session:
            if isinstance(body, CsvDraft):
                session.execute(update(WorkspaceDataset).where(WorkspaceDataset.id == 1)
                                .values(active_version=WorkspaceDataset.active_version))
                get_active(engine, body.version, reader=session)
                prior = session.scalars(select(InventorySnapshot).where(
                    InventorySnapshot.dataset_version == dataset.version, InventorySnapshot.source == "uploaded",
                    InventorySnapshot.snapshot_date == day.isoformat()).order_by(InventorySnapshot.created_at))
                evidence = {key: value for key, value in payload.items() if key != "name"}
                for candidate in prior:
                    if {key: value for key, value in candidate.payload.items() if key != "name"} == evidence:
                        response.status_code = 200
                        return {**snapshot_summary(candidate), **candidate.payload, "reused": True}
                if incremental:
                    active = session.get(ActiveInventory, dataset.version)
                    if active is None or active.snapshot_id != str(incremental):
                        raise HTTPException(409, "Active inventory changed. Review your increment against the current snapshot.")
            session.add(snapshot)
            session.flush()
            result = {**snapshot_summary(snapshot), **payload}
            session.commit()
        return result

    @router.get("/{snapshot_id}")
    def read(snapshot_id: UUID):
        if read_only:
            raise HTTPException(403, "Snapshot history is unavailable in read-only mode.")
        dataset = get_active(engine)
        with Session(engine) as session:
            snapshot = session.get(InventorySnapshot, str(snapshot_id))
            if dataset is None or snapshot is None or snapshot.dataset_version != dataset.version:
                raise HTTPException(404, "This inventory snapshot is outside the active sales version.")
            return {**snapshot_summary(snapshot), **snapshot.payload}

    @router.post("/selection")
    def select_active(body: Selection):
        with Session(engine) as session:
            session.execute(update(WorkspaceDataset).where(WorkspaceDataset.id == 1).values(
                active_version=WorkspaceDataset.active_version))
            workspace = session.get(WorkspaceDataset, 1)
            if workspace.active_version != body.version:
                raise HTTPException(409, "The active sales version changed. Refresh before switching inventory.")
            pointer = session.get(ActiveInventory, body.version)
            expected = str(body.expected_snapshot_id) if body.expected_snapshot_id else None
            if (pointer.snapshot_id if pointer else None) != expected:
                raise HTTPException(409, "Active inventory changed. Review the current selection before confirming again.")
            target = session.get(InventorySnapshot, str(body.snapshot_id)) if body.snapshot_id else None
            if body.snapshot_id and (target is None or target.dataset_version != body.version):
                raise HTTPException(404, "Inventory snapshot does not belong to this sales version.")
            if target and target.payload.get("incremental_base") not in (None, expected):
                raise HTTPException(409, "Active inventory changed after this increment was reviewed.")
            if target and (target.payload["report"]["errors"] or not target.payload["report"]["matched"]):
                raise HTTPException(422, "Fix the snapshot’s errors before activation.")
            if pointer is None:
                pointer = ActiveInventory(dataset_version=body.version)
                session.add(pointer)
            pointer.snapshot_id = target.id if target else None
            session.commit()
        return {"active_snapshot_id": str(body.snapshot_id) if body.snapshot_id else None}

    return router
