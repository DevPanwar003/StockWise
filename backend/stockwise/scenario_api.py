from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import Engine, delete, select, update
from sqlalchemy.orm import Session, defer

from .db import ScenarioRun, timestamp, utc_now
from .demand_api import get_active
from .forecasting import day_string
from .replenishment import money_cents
from .replenishment_api import MAX_UNIT_COST
from .scenarios import DAYS, ENGINE, compare, run
from .supply import MAX_SERIES, forecast_evidence, models_for, supply_context


class Policy(BaseModel):
    lead_days: int = Field(ge=1, le=30)
    review_days: int = Field(ge=1, le=30)
    service_level: float = Field(.95, ge=.5, le=.999)
    safety_policy: Literal["holdout", "manual"] = "holdout"
    manual_safety: float | None = Field(None, ge=0, le=1_000_000)
    budget: Decimal | None = Field(None, ge=0, le=1_000_000_000, decimal_places=2)

    @model_validator(mode="after")
    def require_manual(self):
        if self.safety_policy == "manual" and self.manual_safety is None:
            raise ValueError("Enter a manual safety stock quantity, including explicit zero if intended.")
        return self


class ScenarioRequest(BaseModel):
    version: int = Field(ge=1)
    scope: str = Field("", max_length=4096)
    baseline: Policy
    modified: Policy
    demand_pct: float = Field(0, ge=-100, le=500)
    promotion_lift_pct: float = Field(0, ge=-100, le=500)
    discount_pct: float = Field(0, ge=0, le=100)
    estimate_stock: bool = False
    unit_cost: Decimal | None = Field(None, ge=0, le=MAX_UNIT_COST, decimal_places=2)
    use_observed_price: bool = False


class SaveRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class CompareRequest(BaseModel):
    baseline_id: UUID
    modified_id: UUID


def snapshot_metadata(snapshot: ScenarioRun):
    return {"id": snapshot.id, "name": snapshot.name, "dataset_version": snapshot.dataset_version,
            "scope": snapshot.scope, "created_at": timestamp(snapshot.created_at)}


def compatible_basis(result):
    return (result["dataset"]["version"], result["dataset"]["sha256"], result["dataset"]["as_of"], result["engine"],
            tuple((item["product"], item["store"], item["stock"]["units"], item["stock"]["provenance"],
                   item["stock"]["source_date"], item["cost"]["cents"], item["selling_price"],
                   item["model"]["version"] if item["model"] else None) for item in result["sources"]))


def scenario_router(engine: Engine, processed: Path, artifacts: Path, read_only: bool = False) -> APIRouter:
    router = APIRouter(prefix="/api/scenarios", tags=["Scenario Planner"])

    def load(session, identifier: UUID, saved=False):
        snapshot = session.get(ScenarioRun, str(identifier))
        if snapshot is None or (saved and snapshot.name is None):
            raise HTTPException(404, "This scenario snapshot is unavailable. Run a new comparison if the preview expired.")
        return snapshot

    @router.get("")
    def catalog(response: Response):
        response.headers["Cache-Control"] = "no-store"
        dataset = get_active(engine)
        active = {"version": dataset.version, "filename": dataset.filename} if dataset is not None else None
        with Session(engine) as session:
            saved = session.scalars(select(ScenarioRun).options(defer(ScenarioRun.result))
                                    .where(ScenarioRun.name.is_not(None))
                                    .order_by(ScenarioRun.created_at.desc(), ScenarioRun.id).limit(50))
            return {"dataset": active, "saved": [snapshot_metadata(row) for row in saved]}

    @router.post("/simulate")
    def simulate(body: ScenarioRequest, response: Response):
        response.headers["Cache-Control"] = "no-store"
        dataset = get_active(engine, body.version)
        ctx = supply_context(dataset, processed)
        keys = ctx.keys(body.scope)
        if not keys or len(keys) > MAX_SERIES:
            raise HTTPException(422, f"Select a scope with 1 to {MAX_SERIES} matching series. This scope matched {len(keys)}.")
        horizon = max(DAYS, body.baseline.lead_days + body.baseline.review_days,
                      body.modified.lead_days + body.modified.review_days)
        with Session(engine) as session:
            selections = models_for(session, dataset.version, keys)
        entities = []
        for key in keys:
            stock = ctx.stock(key, body.estimate_stock)
            forecast, errors, model, note = forecast_evidence(ctx, key, selections.get(key), artifacts, horizon)
            series = ctx.index.series.get(key)
            price_day = series.latest_at(ctx.as_of) if body.use_observed_price and series else None
            price = series.days[price_day].business[0] if price_day is not None else None
            if price is not None and price <= 0:
                price = None
            cost = {"cents": money_cents(body.unit_cost) if body.unit_cost is not None else None,
                    "source": "configured" if body.unit_cost is not None else "unavailable", "date": None}
            entities.append({"product": key[0], "store": key[1], "stock": stock, "forecast": forecast,
                             "errors": errors, "model": model, "forecast_note": note, "cost": cost,
                             "selling_price": price, "price_date": day_string(price_day) if price is not None else None})
        result = run(entities, body.baseline.model_dump(), body.modified.model_dump(),
                     body.demand_pct, body.promotion_lift_pct, body.discount_pct)
        result.update(dataset={**ctx.metadata(), "sha256": dataset.sha256}, engine=ENGINE,
                      assumptions=body.model_dump(mode="json", exclude={"version"}))
        if read_only:
            return {"id": str(uuid4()), "name": None, "dataset_version": dataset.version,
                    "scope": body.scope, "created_at": timestamp(utc_now()), "result": result}

        with Session(engine) as session:
            session.execute(delete(ScenarioRun).where(ScenarioRun.name.is_(None),
                                                      ScenarioRun.created_at < utc_now() - timedelta(days=1)))
            snapshot = ScenarioRun(id=str(uuid4()), dataset_version=dataset.version, scope=body.scope, result=result)
            session.add(snapshot)
            session.flush()
            final = {**snapshot_metadata(snapshot), "result": result}
            session.commit()
            return final

    @router.post("/compare")
    def compare_saved(body: CompareRequest):
        with Session(engine) as session:
            left = load(session, body.baseline_id, saved=True)
            right = load(session, body.modified_id, saved=True)
            if compatible_basis(left.result) != compatible_basis(right.result):
                raise HTTPException(422, "Compare saved scenarios with the same dataset, stock and price evidence, series, and model versions.")
            return {"baseline": snapshot_metadata(left), "modified": snapshot_metadata(right), "days": DAYS,
                    "comparison": compare(left.result["modified"], right.result["modified"]),
                    "policies": {"baseline": left.result["assumptions"], "modified": right.result["assumptions"]}}

    @router.get("/{identifier}")
    def detail(identifier: UUID, response: Response):
        response.headers["Cache-Control"] = "no-store"
        with Session(engine) as session:
            snapshot = load(session, identifier, saved=True)
            return {**snapshot_metadata(snapshot), "result": snapshot.result}

    @router.post("/{identifier}/save")
    def save(identifier: UUID, body: SaveRequest):
        name = body.name.strip()
        if not name:
            raise HTTPException(422, "Enter a scenario name.")
        with Session(engine) as session:
            snapshot = load(session, identifier)
            if snapshot.name is None:
                session.execute(update(ScenarioRun).where(ScenarioRun.id == str(identifier), ScenarioRun.name.is_(None))
                                .values(name=name))
                session.commit()
                session.refresh(snapshot)
            return snapshot_metadata(snapshot)

    return router



