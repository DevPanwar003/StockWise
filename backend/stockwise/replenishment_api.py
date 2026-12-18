import hmac
import secrets
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import Engine, update
from sqlalchemy.orm import Session

from .budget_scenarios import compare_budgets
from .db import WorkspaceDataset
from .purchase_orders import ConversionInput, create_order, write_order
from .demand_api import get_active
from .forecasting import day_string
from .joint_safety_stock import JointOptions
from .inventory_timeline import receipt_schedule, snapshot_receipt, valid_units
from .replenishment import MAX_UNIT_COST, ORDER_LIMIT, finalize, money_cents, product_policy
from .replenishment_export import COMPONENTS, POLICY, digest, issue_receipt, purchase_csv, sign
from .replenishment_scope import ExactScope, matching_plan_keys
from .supplier_models import DatasetStockMapping, StockItem, Supplier, SupplierItem
from .supply import MAX_SERIES, forecast_evidence, models_for, supply_context


def numeric_input(value):
    if isinstance(value, bool):
        raise ValueError("Enter a number rather than a Boolean.")
    return value


Fingerprint = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
QuotedField = Literal["unit_cost", "minimum_order", "pack_size", "max_order"]


class QuoteReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    term_id: UUID
    quote_revision: Fingerprint


class LeadQuote(QuoteReference):
    product: str = Field(min_length=1, max_length=4096)
    store: str | None = Field(None, max_length=4096)


class ItemSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product: str = Field(min_length=1, max_length=4096)
    store: str | None = Field(None, max_length=4096)
    unit_cost: Decimal | None = Field(None, ge=0, le=MAX_UNIT_COST, decimal_places=2)
    minimum_order: int | None = Field(None, ge=1, le=ORDER_LIMIT)
    pack_size: int | None = Field(None, ge=1, le=ORDER_LIMIT)
    max_order: int | None = Field(None, ge=0, le=ORDER_LIMIT)
    importance: int | None = Field(None, ge=1, le=5)
    safety_stock: float | None = Field(None, ge=0, le=1_000_000)
    order_units: int | None = Field(None, ge=0, le=ORDER_LIMIT)
    inbound_units: int | None = Field(None, ge=1, le=ORDER_LIMIT)
    inbound_day: int | None = Field(None, ge=1, le=60)
    quote_sources: dict[QuotedField, QuoteReference] | None = Field(None, min_length=1, max_length=4)

    validate_numbers = field_validator(
        "unit_cost", "minimum_order", "pack_size", "max_order", "importance",
        "safety_stock", "order_units", "inbound_units", "inbound_day", mode="before",
    )(numeric_input)

    @model_validator(mode="after")
    def complete_inbound(self):
        if (self.inbound_units is None) != (self.inbound_day is None):
            raise ValueError("Enter both confirmed inbound units and the arrival day.")
        return self


class PlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)
    scope: str = Field("", strict=True, max_length=4096)
    selection: ExactScope | None = None
    lead_days: int = Field(ge=1, le=30)
    review_days: int = Field(ge=1, le=30)
    service_level: float = Field(ge=.5, le=.999)
    budget: Decimal | None = Field(None, ge=0, le=1_000_000_000, decimal_places=2)
    estimate_stock: bool = False
    use_price_proxy: bool = False
    joint: JointOptions | None = None
    lead_quote: LeadQuote | None = None
    items: list[ItemSettings] = Field(default_factory=list, max_length=MAX_SERIES)

    validate_numbers = field_validator("version", "lead_days", "review_days", "service_level", "budget",
                                      mode="before")(numeric_input)

    @model_validator(mode="after")
    def unique_series(self):
        if self.selection is not None and self.scope.strip():
            raise ValueError("Use either scope search or an exact selection.")
        if len({(row.product, row.store) for row in self.items}) != len(self.items):
            raise ValueError("Each product and store may have only one settings entry.")
        return self


class BudgetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    inputs: PlanRequest
    custom_budget: Decimal | None = Field(None, ge=0, le=1_000_000_000, decimal_places=2)
    validate_custom_budget = field_validator("custom_budget", mode="before")(numeric_input)


class EvidenceReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: Fingerprint
    policy: str = Field(max_length=64)
    calculated_at: str = Field(max_length=64)
    components: dict[str, Fingerprint] = Field(max_length=len(COMPONENTS))
    signature: Fingerprint


class ExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    inputs: PlanRequest
    evidence: EvidenceReceipt


class ConvertRequest(ExportRequest):
    purchase: ConversionInput


def input_digest(body: PlanRequest):
    values = body.model_dump(mode="json", exclude={"items"})
    for optional in ("joint", "lead_quote"):
        if values[optional] is None:
            values.pop(optional)
    values["budget"] = money_cents(body.budget) if body.budget is not None else None
    items = []
    for item in sorted(body.items, key=lambda entry: (entry.product, entry.store is not None, entry.store or "")):
        data = item.model_dump(mode="json", exclude_none=True, exclude={"unit_cost"})
        if item.unit_cost is not None:
            data["unit_cost_cents"] = money_cents(item.unit_cost)
        items.append(data)
    return digest({**values, "items": items})


@contextmanager
def evidence_reader(engine):
    with engine.connect() as connection:
        if connection.dialect.name == "postgresql":
            connection = connection.execution_options(isolation_level="REPEATABLE READ")
        elif connection.dialect.name == "sqlite":
            # Enter a read transaction before SELECT even with SQLite legacy transaction control.
            connection.exec_driver_sql("BEGIN")
        else:
            raise RuntimeError("Unsupported purchase planning database.")
        with Session(bind=connection) as reader:
            yield reader


def conflict(code, message):
    return HTTPException(409, detail={"code": code, "message": message})


def cost_for(item, series, as_of, proxy: bool):
    if item and item.unit_cost is not None:
        return {"cents": money_cents(item.unit_cost), "source": "configured", "date": None}
    if proxy and series:
        day = series.latest_at(as_of)
        price = series.days[day].business[0] if day is not None else None
        cents = money_cents(price) if valid_units(price) else None
        if cents is not None and 0 < cents <= MAX_UNIT_COST * 100:
            return {"cents": cents, "source": "selling_price_proxy", "date": day_string(day)}
    return {"cents": None, "source": "unavailable", "date": None}


def verify_quote(reader, version, key, reference, field, value):
    from .supplier_api import terms_data

    mapping = reader.get(DatasetStockMapping, (version, key[0], key[1] or ""))
    term = reader.get(SupplierItem, str(reference.term_id))
    supplier = reader.get(Supplier, term.supplier_id) if term else None
    if (mapping is None or term is None or supplier is None or term.stock_item_id != mapping.stock_item_id
            or term.archived or supplier.archived or term.unit != "each" or value is None or getattr(term, field) != value
            or terms_data(term, reader.get(StockItem, term.stock_item_id), supplier)["quote_revision"] != reference.quote_revision):
        raise conflict("supplier_changed", "A saved supplier quote changed or no longer matches the plan. Refresh it or enter a manual assumption.")
    return supplier.id


def replenishment_router(engine: Engine, processed: Path, artifacts: Path, *, read_only: bool = False) -> APIRouter:
    router = APIRouter(prefix="/api/replenishment", tags=["Replenishment"])
    secret = secrets.token_bytes(32)

    @router.get("")
    def catalog(response: Response):
        response.headers["Cache-Control"] = "no-store"
        dataset = get_active(engine)
        return {"dataset": supply_context(dataset, processed, inventory_engine=engine).metadata() if dataset is not None else None}

    def calculate(body: PlanRequest, reader: Session, comparison: BudgetRequest | None = None):
        if read_only and (body.joint is not None or body.lead_quote or any(item.quote_sources for item in body.items)):
            raise HTTPException(403, "Supplier history is unavailable in the public demo.")
        dataset = get_active(engine, reader=reader)
        if dataset is None or dataset.version != body.version:
            raise conflict("dataset_changed", "The active sales dataset changed. Refresh and recalculate the purchase plan.")
        ctx = supply_context(dataset, processed, inventory_engine=engine, reader=reader)
        keys = matching_plan_keys(ctx.keys(""), body.scope, body.selection)
        lead_supplier = None
        if body.lead_quote:
            key = body.lead_quote.product, body.lead_quote.store
            if key not in keys:
                raise HTTPException(422, "The saved lead quote must belong to a series in scope.")
            lead_supplier = verify_quote(reader, body.version, key, body.lead_quote, "lead_days", body.lead_days)
        overview = {"dataset": ctx.metadata(), "matching_series": len(keys), "max_series": MAX_SERIES,
                    "assumptions": body.model_dump(mode="json", exclude={"items", "version"} | {name for name in ("joint", "lead_quote") if getattr(body, name) is None})}
        if len(keys) > MAX_SERIES:
            return {**overview, "limited": True, "rows": [], "summary": None}, None
        item_settings = {(item.product, item.store): item for item in body.items}
        if set(item_settings).difference(keys):
            raise HTTPException(422, "Item settings must refer to a product and store in the current scope.")
        selections = models_for(reader, dataset.version, keys, prefer_planning=True)
        rows, inventory, model_evidence, forecast_values = [], [], [], []
        for key in keys:
            item = item_settings.get(key)
            quote_sources = item.quote_sources if item else None
            for field, ref in (quote_sources or {}).items():
                verify_quote(reader, body.version, key, ref, field, getattr(item, field))
            settings = item.model_dump(mode="json", exclude={"product", "store", "quote_sources"}, exclude_none=True) if item else {}
            stock = dict(ctx.stock(key, body.estimate_stock))
            if stock["units"] is not None and not valid_units(stock["units"]):
                stock.update(units=None, provenance="unavailable", reason="Current stock evidence is invalid.",
                             invalid_stock=True)
            if not valid_units(stock["source_units"]):
                stock["source_units"] = None
            inbound = stock["inbound_units"]
            if inbound is not None and (type(inbound) is not int or not 0 <= inbound <= ORDER_LIMIT):
                stock.update(inbound_units=None, invalid_inbound=True)
            protection = body.lead_days + body.review_days
            schedule = None
            as_of = ctx.assessment_day(key)
            inbound_source = "planner" if "inbound_units" in settings else None
            inbound_note = None
            if inbound_source:
                if stock["inbound_units"] or stock.get("ledger_receipts") or stock.get("invalid_inbound"):
                    inbound_note = ("The planner override replaces purchase-order inbound." if stock.get("source_kind") == "ledger"
                                    else "The planner override replaces snapshot inbound.")
                stock.pop("invalid_inbound", None)
                if settings["inbound_day"] > protection:
                    inbound_note = "Planner inbound arrives outside the protection period."
            elif stock["source_kind"] == "ledger":
                schedule, inbound_note = receipt_schedule(stock, as_of, protection)
                inbound_source = "purchase_orders" if schedule else None
            else:
                day, inbound_note = snapshot_receipt(stock, as_of, protection)
                if day is not None:
                    settings.update(inbound_units=stock["inbound_units"], inbound_day=day)
                    inbound_source = stock["source_kind"]
            joint = {"joint_request": (reader, body.joint, body.lead_days, body.review_days, body.service_level)} if (
                body.joint is not None and "safety_stock" not in settings) else {}
            forecast, errors, model, forecast_note = forecast_evidence(
                ctx, key, selections.get(key), artifacts, protection,
                ((body.lead_days, protection), body.service_level) if "safety_stock" not in settings else None,
                **joint,
            )
            selection = selections.get(key)
            run, choice, saved = selection if selection is not None else (None, None, None)
            inventory.append([key, stock])
            identity = {name: value for name, value in (model or {}).items() if name not in {"saved_horizon", "safety_calibration"}}
            model_evidence.append([key, run.id if run else None, choice["model"] if choice else None, identity])
            calibration = (model or {}).get("safety_calibration", {})
            forecast_values.append([key, forecast, errors, calibration,
                                    [saved.series_id, saved.origin, saved.values] if saved else None])
            cost = cost_for(item, ctx.index.series.get(key), as_of, body.use_price_proxy)
            row = product_policy(stock, forecast, errors, body.lead_days, body.review_days, body.service_level, settings, cost,
                                 calibration=calibration, inbound_schedule=schedule)
            rows.append({**row, "product": key[0], "store": key[1], "stock": stock,
                         "forecast_model": model, "forecast_note": forecast_note, "inbound_source": inbound_source,
                         "inbound_note": inbound_note,
                         **({"quote_sources": item.model_dump(mode="json")["quote_sources"]} if quote_sources else {})})
        rows.sort(key=lambda row: (not bool(row["suggested_units"]), -(row["priority"] or 0), row["product"], row["store"] or ""))
        if comparison is not None:
            return compare_budgets(rows, money_cents(body.budget),
                                   money_cents(comparison.custom_budget) if comparison.custom_budget is not None else None,
                                   body.service_level), None
        summary = finalize(rows, money_cents(body.budget) if body.budget is not None else None)
        incomplete = (body.budget is not None and summary["unpriced_orders"] > 0) or any(
            row["purchase_feasibility"] == "needs_input"
            or (body.budget is not None and row["suggested_units"] and row["cost"]["cents"] is None)
            for row in rows
        )
        if summary["edit_errors"]:
            summary.update(optimization="invalid_input", export_ready=False)
        elif summary["over_budget"]:
            summary.update(optimization="commitment_blocked", export_ready=False)
        elif incomplete:
            summary.update(optimization="incomplete_evidence", export_ready=False)
        result = {**overview, "limited": False, "rows": rows, "summary": summary}
        if lead_supplier is not None:
            result["lead_supplier_id"] = lead_supplier
        snapshot = ctx.snapshot
        components = {
            "dataset": digest([dataset.id, dataset.version, dataset.sha256, dataset.report_id, dataset.mapping]),
            "inventory": digest([ctx.as_of, [snapshot.id, snapshot.source, snapshot.snapshot_date, snapshot.payload]
                                 if snapshot else None, inventory]),
            "inputs": input_digest(body),
            "model": digest(model_evidence),
            "forecast": digest(forecast_values),
            "result": digest({**result, "rows": [{k: v for k, v in row.items() if k != "settings"} for row in rows]}),
        }
        return result, components

    @router.post("")
    def plan(body: PlanRequest):
        with evidence_reader(engine) as reader:
            result, components = calculate(body, reader)
            return {**result, "evidence": issue_receipt(secret, components) if components is not None else None}

    @router.post("/budget-scenarios")
    def budget_scenarios(body: BudgetRequest, response: Response):
        if body.inputs.budget is None:
            raise HTTPException(422, "Set a current budget before comparing scenarios.")
        response.headers["Cache-Control"] = "no-store"
        with evidence_reader(engine) as reader:
            result, _ = calculate(body.inputs, reader, body)
        if result.get("limited"):
            raise HTTPException(422, "Narrow the product and store scope before comparing budgets.")
        return result

    def verified_plan(body: ExportRequest, reader: Session):
        receipt = body.evidence.model_dump(exclude={"signature"})
        if (receipt["policy"] != POLICY or set(receipt["components"]) != set(COMPONENTS)
                or not hmac.compare_digest(sign(secret, receipt), body.evidence.signature)):
            raise conflict("unverifiable", "The plan receipt cannot be verified. Recalculate before exporting.")
        if input_digest(body.inputs) != receipt["components"]["inputs"]:
            raise conflict("inputs_changed", "Planning inputs changed. Recalculate before exporting.")
        result, current = calculate(body.inputs, reader)
        reasons = {
            "dataset": ("dataset_changed", "The active sales dataset changed."),
            "inventory": ("inventory_changed", "Active inventory evidence changed."),
            "model": ("model_changed", "Selected model evidence changed."),
            "forecast": ("forecast_changed", "Planning forecast or supplier evidence changed."),
            "result": ("plan_changed", "The recalculated purchase plan differs."),
        }
        if current is None:
            raise conflict("plan_changed", "The current scope exceeds the planning limit. Recalculate a narrower plan.")
        for component, (code, message) in reasons.items():
            if current[component] != receipt["components"][component]:
                raise conflict(code, message + " Recalculate before exporting.")
        if not result["summary"]["export_ready"] or not any(row["planned_units"] > 0 for row in result["rows"]):
            raise HTTPException(422, detail={"code": "export_blocked",
                                            "message": "The plan has no exportable orders. Review constraints and budget."})
        return result, receipt

    @router.post("/export", response_class=Response)
    def export(body: ExportRequest):
        with evidence_reader(engine) as reader:
            result, receipt = verified_plan(body, reader)
            content = purchase_csv(result, receipt)
            filename = f'stockwise-purchase-plan-{result["dataset"]["as_of"]}.csv'
            return Response(content, media_type="text/csv", headers={
                "Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store",
            })

    @router.post("/convert", status_code=201)
    def convert(body: ConvertRequest):
        def operation(session):
            session.execute(update(WorkspaceDataset).where(WorkspaceDataset.id == 1)
                            .values(active_version=WorkspaceDataset.active_version))
            result, receipt = verified_plan(body, session)
            if result.get("lead_supplier_id") not in (None, str(body.purchase.supplier_id)):
                raise HTTPException(422, "The order supplier must match the quote used for the signed lead time.")
            rows = {(row["product"], row["store"]): row for row in result["rows"] if row["planned_units"] > 0}
            return create_order(session, body.purchase, body.inputs.version, source_plan_id=receipt["id"], plan_rows=rows)

        return write_order(engine, body.purchase, "converted", [body.evidence.id, body.evidence.signature, input_digest(body.inputs)],
                           operation, repeatable=True)

    return router
