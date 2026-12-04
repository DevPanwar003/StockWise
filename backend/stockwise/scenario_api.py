from datetime import timedelta
from types import SimpleNamespace
from decimal import Decimal
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator
from sqlalchemy import Engine, delete, select, update
from sqlalchemy.orm import Session, defer

from .db import ScenarioRun, timestamp, utc_now
from .demand_api import get_active
from .forecasting import day_string
from .replenishment import money_cents
from .inventory_risk import MAX_FORECAST_AGE
from .inventory_timeline import receipt_schedule, valid_units
from .ledger import outstanding_orders
from .joint_scenarios import compare_strategies
from .multi_supplier_api import MultiSupplierRequest, history, select_offers
from .purchase_invoices import CURRENCY_SCALES
from .replenishment_api import ItemSettings, MAX_UNIT_COST, evidence_reader, numeric_input
from .replenishment_export import digest
from .replenishment_scope import ExactScope, matching_plan_keys
from .scenarios import DAYS, compare as compare_legacy
from .scenario_timeline import ENGINE, compare, side
from .stock_transfer_api import Route
from .supplier_models import DatasetStockMapping
from .supply import MAX_SERIES, forecast_evidence, models_for, supply_context


class Transfers(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product: str = Field(min_length=1, max_length=4096)
    confirms_same_each: StrictBool
    routes: list[Route] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def validate_routes(self):
        pairs = {(route.donor, route.recipient) for route in self.routes}
        if (not self.product.strip() or not self.confirms_same_each or len(pairs) != len(self.routes)
                or any(not r.donor.strip() or not r.recipient.strip() or r.donor == r.recipient or r.minimum > r.capacity
                       for r in self.routes)):
            raise ValueError("Use distinct exact store routes and confirm equivalent product and each units.")
        return self


class Policy(BaseModel):
    lead_days: int = Field(ge=1, le=30)
    review_days: int = Field(ge=1, le=30)
    service_level: float = Field(.95, ge=.5, le=.999)
    safety_policy: Literal["holdout", "manual"] = "holdout"
    manual_safety: float | None = Field(None, ge=0, le=1_000_000)
    budget: Decimal | None = Field(None, ge=0, le=1_000_000_000, decimal_places=2)

    purchase_mode: Literal["replenishment", "none", "multi_supplier"] = "replenishment"
    supplier_delay_days: int = Field(0, strict=True, ge=0, le=30)
    multi: MultiSupplierRequest | None = None
    transfers: Transfers | None = None

    validate_numbers = field_validator("lead_days", "review_days", "service_level", "manual_safety", "budget", mode="before")(numeric_input)

    @property
    def effective_lead(self):
        return self.lead_days + self.supplier_delay_days

    @model_validator(mode="after")
    def require_manual(self):
        if self.safety_policy == "manual" and self.manual_safety is None:
            raise ValueError("Enter a manual safety stock quantity, including explicit zero if intended.")
        if self.effective_lead > 30:
            raise ValueError("Lead time plus supplier delay must fit within the 30-day lead limit.")
        if (self.purchase_mode == "multi_supplier") != (self.multi is not None):
            raise ValueError("Provide saved supplier selections only for multi-supplier planning.")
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
    selection: ExactScope | None = None
    horizon: Literal[7, 14, 30] = DAYS
    currency: str | None = None
    holding_cost_per_unit_day: Decimal | None = Field(None, ge=0, le=MAX_UNIT_COST, decimal_places=3)
    shortage_cost_per_unit: Decimal | None = Field(None, ge=0, le=MAX_UNIT_COST, decimal_places=3)
    joint_service_target: float | None = Field(None, ge=0, le=1)
    items: list[ItemSettings] = Field(default_factory=list, max_length=MAX_SERIES)

    validate_numbers = field_validator("version", "horizon", "demand_pct", "promotion_lift_pct", "discount_pct",
                                      "unit_cost", "holding_cost_per_unit_day", "shortage_cost_per_unit", "joint_service_target", mode="before")(numeric_input)

    @model_validator(mode="after")
    def consistent_evidence(self):
        if self.selection and self.scope.strip():
            raise ValueError("Choose either exact identifiers or a scope search.")
        if any(row.quote_sources for row in self.items):
            raise ValueError("Use hypothetical cost and constraint assumptions or the scenario saved-quote selectors.")
        if len({(row.product, row.store) for row in self.items}) != len(self.items):
            raise ValueError("Use one settings row per exact series.")
        if self.currency is not None and self.currency not in CURRENCY_SCALES:
            raise ValueError("Choose a supported scenario currency.")
        if self.currency is None and (self.holding_cost_per_unit_day is not None or self.shortage_cost_per_unit is not None):
            raise ValueError("Declare the currency for holding and shortage costs.")
        for policy in (self.baseline, self.modified):
            if policy.multi and (policy.multi.version != self.version or policy.multi.currency != self.currency
                                 or policy.multi.horizon != self.horizon or any(row.order_units is not None for row in self.items)):
                raise ValueError("Use the same version, currency and horizon for supplier quotes. Assign manual quantities to their supplier quotes.")
            if policy.transfers and any(amount is not None for route in policy.transfers.routes
                    for amount in (route.transfer_unit_cost, route.purchase_unit_cost)) and self.currency is None:
                raise ValueError("Declare the currency for transfer cost assumptions.")
        return self


class SaveRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class CompareRequest(BaseModel):
    baseline_id: UUID
    modified_id: UUID


def snapshot_metadata(snapshot: ScenarioRun):
    return {"id": snapshot.id, "name": snapshot.name, "dataset_version": snapshot.dataset_version,
            "scope": snapshot.scope, "created_at": timestamp(snapshot.created_at)}


def compatible_basis(result):
    if result["engine"] == ENGINE:
        return (ENGINE, result["basis_digest"])
    return (result["dataset"]["version"], result["dataset"]["sha256"], result["dataset"]["as_of"], result["engine"],
            tuple((item["product"], item["store"], item["stock"]["units"], item["stock"]["provenance"],
                   item["stock"]["source_date"], item["cost"]["cents"], item["selling_price"],
                   item["model"]["version"] if item["model"] else None) for item in result["sources"]))


def simulate_comparison(ctx, reader, dataset, artifacts, body):
    keys = matching_plan_keys(ctx.keys(""), body.scope, body.selection)
    if not keys or len(keys) > MAX_SERIES:
        raise HTTPException(422, f"Select 1 to {MAX_SERIES} matching series. This scope matched {len(keys)}.")
    policies = (body.baseline, body.modified)
    settings = {(row.product, row.store): row.model_dump(exclude={"product", "store", "quote_sources"}, exclude_none=True)
                for row in body.items}
    if set(settings) - set(keys):
        raise HTTPException(422, "Planning settings must belong to a series in the scenario scope.")
    for policy in policies:
        if policy.multi and (policy.multi.product, policy.multi.store) not in keys:
            raise HTTPException(422, "The supplier series must be in the comparison scope.")
        if policy.transfers and any((policy.transfers.product, store) not in keys
                for route in policy.transfers.routes for store in (route.donor, route.recipient)):
            raise HTTPException(422, "Transfer routes must use exact series in the comparison scope.")
    horizon = max(body.horizon, *(p.effective_lead + p.review_days for p in policies))
    selections = models_for(reader, dataset.version, keys, prefer_planning=True)
    entities = {}
    today = utc_now().date()
    mappings = {key: reader.get(DatasetStockMapping, (dataset.version, key[0], key[1] or "")) for key in keys}
    schedules = outstanding_orders(reader, [mapping.stock_item_id for mapping in mappings.values() if mapping])
    for key in keys:
        as_of = ctx.assessment_day(key)
        stock = ctx.stock(key, body.estimate_stock)
        blocked = None if valid_units(stock["units"]) else stock["reason"]
        warning = ("Historical stock assessment is stale for live decisions. This scenario starts on the recorded as-of date."
                   if not 0 <= today.toordinal() - as_of <= MAX_FORECAST_AGE else None)
        if as_of > today.toordinal():
            blocked = "Inventory assessment is in the future."
        if stock["source_kind"] == "simulated":
            warning = "Starting inventory is simulated."
        mapping = mappings[key]
        manual = settings.get(key, {})
        receipts, inbound_note = receipt_schedule(stock, as_of, horizon)
        uncertain_inbound = bool(inbound_note and inbound_note != "Confirmed inbound arrives outside the planning window.")
        if "inbound_day" in manual:
            receipts = {manual["inbound_day"]: manual["inbound_units"]}
            inbound_note = "Manual inbound replaces confirmed inbound for this hypothetical scenario."
        elif mapping and schedules[mapping.stock_item_id] and stock["source_kind"] != "ledger":
            blocked = "Snapshot inbound cannot be reconciled with existing purchase orders for this exact item."
        warning = " ".join(part for part in (warning, inbound_note) if part) or None
        forecast, _, model, note = forecast_evidence(ctx, key, selections.get(key), artifacts, horizon)
        calibration = {}
        for policy in policies:
            fingerprint = policy.effective_lead, policy.review_days, policy.service_level
            if blocked or policy.safety_policy == "manual" or "safety_stock" in manual or fingerprint in calibration:
                continue
            lead, review, service = fingerprint
            _, _, equivalent, _ = forecast_evidence(ctx, key, selections.get(key), artifacts, horizon,
                                                       ((lead, lead + review), service))
            calibration[fingerprint] = (equivalent or {}).get("safety_calibration", {})
        series = ctx.index.series.get(key)
        price_day = series.latest_at(as_of) if body.use_observed_price and series else None
        price = series.days[price_day].business[0] if price_day is not None else None
        if price is not None and price <= 0:
            price = None
        quote = manual.get("unit_cost", body.unit_cost)
        cost = {"cents": money_cents(quote) if quote is not None else None,
                "source": "configured" if quote is not None else "unavailable", "date": None}
        entities[key] = {"product": key[0], "store": key[1], "as_of": as_of, "stock": stock, "forecast": forecast,
                         "calibration": calibration, "model": model, "forecast_note": note, "cost": cost,
                         "selling_price": price, "price_date": day_string(price_day) if price is not None else None,
                         "receipts": receipts, "settings": manual, "blocked": blocked, "warning": warning,
                         "mapping": mapping is not None, "uncertain_inbound": uncertain_inbound}

    def multi_inputs(policy):
        request = policy.multi
        if request is None:
            return None
        key = request.product, request.store
        scale = 10 ** CURRENCY_SCALES[request.currency]
        budget = min(request.budget, policy.budget) if policy.budget is not None else request.budget
        mapping = mappings[key]
        if mapping is None:
            return key, [], 0, scale, request.ending_reserve, "No exact persistent stock mapping for the hypothetical suppliers."
        evidence, _ = history(reader, request, today)
        offers, info, manual_rejected, reason = select_offers(reader, request, mapping, today,
            entities[key]["as_of"], evidence, delay=policy.supplier_delay_days)
        if manual_rejected:
            reason = reason or "A manual supplier commitment cannot be honored in this scenario."
        if not offers and not reason:
            reason = next((row["reason"] for row in info if row["reason"]), "No eligible hypothetical supplier quotes.")
        return key, offers, int(budget * scale), scale, request.ending_reserve, reason

    costs = SimpleNamespace(holding=float(body.holding_cost_per_unit_day) if body.holding_cost_per_unit_day is not None else None,
                            shortage=float(body.shortage_cost_per_unit) if body.shortage_cost_per_unit is not None else None)
    left = side(entities, body.baseline, body.horizon, costs, multi=multi_inputs(body.baseline))
    modified_multi = multi_inputs(body.modified)
    right = side(entities, body.modified, body.horizon, costs, demand_pct=body.demand_pct,
                 lift_pct=body.promotion_lift_pct, discount_pct=body.discount_pct, multi=modified_multi)
    joint = (compare_strategies(entities, body, costs, modified_multi, today.toordinal())
             if body.joint_service_target is not None else None)
    sources = [{key: value for key, value in entity.items() if key not in ("calibration", "settings", "mapping", "uncertain_inbound")}
               for entity in entities.values()]
    assumptions = body.model_dump(mode="json", exclude={"version"})
    basis_sources = [{**source, "forecast": source["forecast"][:body.horizon]} for source in sources]
    return {"dataset": {**ctx.metadata(), "sha256": dataset.sha256}, "engine": ENGINE, "assumptions": assumptions,
            "basis_digest": digest([dataset.version, dataset.sha256, body.horizon, body.currency,
                                   assumptions["holding_cost_per_unit_day"], assumptions["shortage_cost_per_unit"], basis_sources]),
            "days": body.horizon, "joint": joint, "baseline": left, "modified": right, "comparison": compare(left, right), "sources": sources}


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
        if read_only and (body.joint_service_target is not None or
                          any(policy.multi or policy.transfers for policy in (body.baseline, body.modified))):
            raise HTTPException(403, "Supplier and transfer simulations are unavailable in the public demo.")
        with evidence_reader(engine) as reader:
            dataset = get_active(engine, body.version, reader=reader)
            ctx = supply_context(dataset, processed, inventory_engine=engine, reader=reader)
            result = simulate_comparison(ctx, reader, dataset, artifacts, body)
        scope = body.scope or (body.selection.product or body.selection.store or "" if body.selection else "")
        if read_only:
            return {"id": str(uuid4()), "name": None, "dataset_version": dataset.version,
                    "scope": scope, "created_at": timestamp(utc_now()), "result": result}

        with Session(engine) as session:
            session.execute(delete(ScenarioRun).where(ScenarioRun.name.is_(None),
                                                      ScenarioRun.created_at < utc_now() - timedelta(days=1)))
            snapshot = ScenarioRun(id=str(uuid4()), dataset_version=dataset.version, scope=scope, result=result)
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
            comparison = compare if left.result["engine"] == ENGINE else compare_legacy
            return {"baseline": snapshot_metadata(left), "modified": snapshot_metadata(right), "days": left.result["days"],
                    "comparison": comparison(left.result["modified"], right.result["modified"]),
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



