from collections import defaultdict
from datetime import date
from decimal import Decimal
import logging
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response
from pydantic import Field, StrictBool, field_validator
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from .artifact_paths import uuid_path
from .acquisition_cost import acquisition_cost
from .ledger import financial_stock_history
from .automatic_selection import profile_demand
from .business_recommendations import prioritized, recommend
from .business_insights import business_report, risk_finding
from .db import ModelRun, utc_now
from .demand import Filters
from .demand_api import get_active, load_index
from .explainability import explain
from .feature_api import feature_index
from .features import HolidayCalendar
from .forecast_studio_api import SeriesRequest, model_metadata, usable_models
from .financial_intelligence import financial_metrics
from .forecasting import day_string, feature_matrix
from .inventory_classification import Basis, Identifier, PurchaseCost, Thresholds, classify
from .inventory_policy import PolicyDefaults, ReviewDays, recommend_policy, review_days
from .inventory_risk import HORIZON, evaluate
from .model_api import load_artifact
from .replenishment import total_if_complete
from .replenishment_api import ItemSettings, numeric_input
from .inventory_timeline import valid_units
from .stock_review import StockThresholds, assess_stock
from .supplier_intelligence import CurrencyCode, SupplierComparison, compare_quotes
from .supply import forecast_evidence, models_for, supply_context

logger = logging.getLogger(__name__)
REFERENCE_ROWS = 90
MAX_RECOMMENDATION_SERIES = 20


class InsightRequest(SeriesRequest):
    product: str | None = Field(None, min_length=1, max_length=4096)
    lookback: Literal[90, 180, 365] = 90


class ClassificationRequest(InsightRequest):
    basis: Basis = "revenue"
    thresholds: Thresholds = Field(default_factory=Thresholds)
    costs: list[PurchaseCost] = Field(default_factory=list, max_length=1000)


class PolicyRequest(ClassificationRequest):
    target_product: Identifier
    target_store: Identifier | None = None
    lead_days: ReviewDays | None = None
    supplier: ItemSettings | None = None
    defaults: PolicyDefaults = Field(default_factory=PolicyDefaults)


class StockReviewRequest(InsightRequest):
    thresholds: StockThresholds = Field(default_factory=StockThresholds)
    costs: list[PurchaseCost] = Field(default_factory=list, max_length=1000)
    offset: int = Field(0, ge=0)


class FinancialRequest(InsightRequest):
    product: Identifier
    currency: CurrencyCode
    currency_matched: StrictBool = False
    quote: PurchaseCost | None = None
    carrying_rate: Decimal | None = Field(None, ge=0, le=1)
    stockout_penalty: Decimal | None = Field(None, ge=0, le=100_000, decimal_places=2)
    forecast_days: int = Field(30, ge=7, le=60)

    validate_assumptions = field_validator("carrying_rate", "stockout_penalty", "forecast_days",
                                           mode="before")(numeric_input)


class BusinessRecommendationRequest(ClassificationRequest):
    currency: CurrencyCode | None = None
    stockout_penalty: Decimal | None = Field(None, ge=0, le=100_000, decimal_places=2)
    lead_days: ReviewDays | None = None
    stock_thresholds: StockThresholds = Field(default_factory=StockThresholds)
    supplier: SupplierComparison | None = None

    validate_numbers = field_validator("stockout_penalty", "lead_days", mode="before")(numeric_input)


class ExplanationRequest(SeriesRequest):
    run_id: UUID
    model: str = Field(max_length=30)


def classification_report(body: ClassificationRequest, sales):
    end = sales.dates[-1]
    start = date.fromordinal(max(sales.dates[0].toordinal(), end.toordinal() - body.lookback + 1))
    costs = {(item.product, item.store): item.unit_cost for item in body.costs}
    if len(costs) != len(body.costs):
        raise HTTPException(422, "Enter one purchase cost per exact product and store.")
    filters = Filters(start=start, end=end, product=body.product, store=body.store, category=body.category)
    return classify(sales, filters, body.basis, costs, body.thresholds)


def stock_scope(ctx, sales, body):
    ordered = ctx.keys("")
    snapshot_only = set(ctx.snapshot_rows or {}).difference(ordered)
    ordered.extend(sorted(snapshot_only, key=lambda key: (key[0], key[1] or "")))
    keys = [key for key in ordered if (body.product is None or key[0] == body.product)
            and (body.store is None or key[1] == body.store)]
    if body.category is not None:
        members = {(row.product, row.store) for row in sales.matching(
            Filters(product=body.product, store=body.store, category=body.category))}
        keys = [key for key in keys if key in members]
    return keys


def observed_stock_demand(ctx, key, start):
    series = ctx.index.series.get(key)
    invalid = ctx.inventory.invalid_demand_days.get(key, set())
    return {day: series.days[day].units for day in range(start, ctx.assessment_day(key) + 1)
            if series is not None and day in series.days and day not in invalid and valid_units(series.days[day].units)}


def forecast_signals(selection):
    if not selection:
        return {}
    run, choice, _ = selection
    signals = {**(run.result or {}).get("monitoring", {}), **(choice or {}).get("monitoring", {})}
    return signals


def forecast_alerts(selection):
    return sorted(name for name, signal in forecast_signals(selection).items() if signal.get("status") == "detected")


def insights_router(engine: Engine, processed: Path, artifacts: Path) -> APIRouter:
    router = APIRouter(prefix="/api/insights", tags=["Insights"])

    @router.get("")
    def catalog(response: Response):
        response.headers["Cache-Control"] = "no-store"
        dataset = get_active(engine)
        if dataset is None:
            return {"dataset": None}
        mapping = dataset.mapping or {}
        return {"dataset": {"version": dataset.version, "filename": dataset.filename,
                            "store_mapped": "store_id" in mapping, "category_mapped": "category" in mapping}}

    @router.post("")
    def report(body: InsightRequest, response: Response):
        response.headers["Cache-Control"] = "no-store"
        dataset = get_active(engine, body.version)
        sales = load_index(dataset, processed)
        end = sales.dates[-1]
        start = date.fromordinal(max(sales.dates[0].toordinal(), end.toordinal() - body.lookback + 1))
        result = business_report(sales, Filters(start=start, end=end, product=body.product, store=body.store,
                                                category=body.category), end, dataset.mapping or {})
        if body.product and (body.store or "store_id" not in (dataset.mapping or {})) and result["summary"]["records"]:
            ctx = supply_context(dataset, processed, inventory_engine=engine)
            key = body.product, body.store
            stock = ctx.stock(key, False)
            if stock["provenance"] == "observed":
                with Session(engine) as session:
                    selection = models_for(session, dataset.version, [key]).get(key)
                forecasts, errors, model, _ = forecast_evidence(ctx, key, selection, artifacts, HORIZON)
                if model and forecasts:
                    risk = risk_finding(evaluate(stock, forecasts, errors, ctx.assessment_day(key), 7, .95), day_string(ctx.assessment_day(key)), model)
                    if risk:
                        result["findings"].append(risk)
        return {**result, "start": start, "end": end}

    @router.post("/classification")
    def classification(body: ClassificationRequest, response: Response):
        response.headers["Cache-Control"] = "no-store"
        dataset = get_active(engine, body.version)
        sales = load_index(dataset, processed)
        return classification_report(body, sales)

    @router.post("/inventory-policy")
    def inventory_policy(body: PolicyRequest, response: Response):
        response.headers["Cache-Control"] = "no-store"
        dataset = get_active(engine, body.version)
        sales = load_index(dataset, processed)
        report = classification_report(body, sales)
        key = body.target_product, body.target_store
        row = next((item for item in report["rows"] if (item["product"], item["store"]) == key), None)
        if row is None:
            raise HTTPException(404, "No observations match the exact product and store in this classification scope.")
        if body.supplier and (body.supplier.product, body.supplier.store) != key:
            raise HTTPException(422, "Supplier settings must belong to this exact product and store.")
        settings = body.supplier.model_dump(exclude_none=True) if body.supplier else {}
        if "unit_cost" not in settings:
            settings["unit_cost"] = next((item.unit_cost for item in body.costs if (item.product, item.store) == key), None)
        observations = defaultdict(float)
        for sale in sales.matching(Filters(start=report["start"], end=report["end"], product=key[0], store=key[1],
                                           category=body.category)):
            if sale.store == key[1]:
                observations[sale.day.toordinal()] += sale.units
        profile = profile_demand(tuple(observations), tuple(observations.values()))
        ctx = supply_context(dataset, processed, inventory_engine=engine)
        with Session(engine) as session:
            selection = models_for(session, dataset.version, [key], prefer_planning=True).get(key)
            drift = forecast_alerts(selection)
            span = (body.lead_days or 0) + review_days(row, body.defaults, drift)
            predictions, _, model, note = forecast_evidence(ctx, key, selection, artifacts, span)
        return {**recommend_policy(row, profile, body.defaults, predictions, model, drift, body.lead_days, settings),
                "forecast_note": note, "basis": report["basis"], "start": report["start"], "end": report["end"]}

    @router.post("/stock-review")
    def stock_review(body: StockReviewRequest, response: Response):
        response.headers["Cache-Control"] = "no-store"
        dataset = get_active(engine, body.version)
        ctx = supply_context(dataset, processed, inventory_engine=engine)
        keys = stock_scope(ctx, load_index(dataset, processed), body)
        costs = {(item.product, item.store): item.unit_cost for item in body.costs}
        if len(costs) != len(body.costs):
            raise HTTPException(422, "Enter one purchase cost per exact product and store.")

        page_size = 20
        page = keys[body.offset:body.offset + page_size]
        start = max(1, ctx.as_of - body.lookback + 1)
        rows = []
        with Session(engine) as session:
            selected = models_for(session, dataset.version, page, prefer_planning=True)
            for key in page:
                as_of = ctx.assessment_day(key)
                observed = observed_stock_demand(ctx, key, max(1, as_of - body.lookback + 1))
                values, _, model, note = forecast_evidence(
                    ctx, key, selected.get(key), artifacts, body.thresholds.forecast_days,
                )
                result = assess_stock(ctx.stock(key, False), observed, as_of, body.lookback,
                                      body.thresholds, values, model, costs.get(key))
                rows.append({"product": key[0], "store": key[1], **result, "forecast_note": note})
        return {"start": day_string(start), "as_of": day_string(ctx.as_of), "rows": rows,
                "total_series": len(keys), "offset": body.offset,
                "next_offset": body.offset + page_size if body.offset + page_size < len(keys) else None}

    @router.post("/supplier-comparison")
    def supplier_comparison(body: SupplierComparison, response: Response):
        response.headers["Cache-Control"] = "no-store"
        dataset = get_active(engine, body.version)
        sales = load_index(dataset, processed)
        matching = sales.matching(Filters(product=body.product, store=body.store, category=body.category))
        if not any(row.store == body.store for row in matching):
            raise HTTPException(404, "No observations match this exact product and store in the active scope.")
        return compare_quotes(body)

    @router.post("/financial")
    def financial_review(body: FinancialRequest, response: Response):
        response.headers["Cache-Control"] = "no-store"
        dataset = get_active(engine, body.version)
        sales = load_index(dataset, processed)
        ctx = supply_context(dataset, processed, inventory_engine=engine)
        key = body.product, body.store
        matches = sales.matching(Filters(product=body.product, store=body.store, category=body.category))
        if not any(row.store == body.store for row in matches):
            raise HTTPException(404, "No sales match this exact product and store in the active scope.")
        if body.quote is not None and (body.quote.product, body.quote.store) != key:
            raise HTTPException(422, "The purchase quote must belong to this exact product and store.")
        as_of = ctx.assessment_day(key)
        start = max(sales.dates[0].toordinal(), as_of - body.lookback + 1)
        rows = (row for row in sales.matching(Filters(start=date.fromordinal(start), end=date.fromordinal(as_of),
                 product=body.product, store=body.store)) if row.store == body.store)
        stock = ctx.stock(key, False)
        with Session(engine) as session:
            selected = models_for(session, dataset.version, [key], prefer_planning=True).get(key)
            forecast, _, model, note = forecast_evidence(ctx, key, selected, artifacts, body.forecast_days)
            acquisition, implied_unit = acquisition_cost(session, dataset.version, key, body.currency, start, as_of)
            valuation_period = ({"start": acquisition["start"], "end": acquisition["end"]}
                                if implied_unit is not None and body.quote is None else None)
            invoice_end = utc_now().date().toordinal()
            if invoice_end != as_of:
                # Show recent posted documents separately. They cannot value an older stock position.
                acquisition, _ = acquisition_cost(session, dataset.version, key, body.currency,
                                                   invoice_end - body.lookback + 1, invoice_end)
            history = financial_stock_history(session, stock, ctx.inventory.snapshots.get(key, {}), start, as_of)
        cost = body.quote.unit_cost if body.quote else implied_unit
        invalid = {day for day in ctx.inventory.invalid_demand_days.get(key, ()) if start <= day <= as_of}
        result = financial_metrics(rows, stock, history, invalid,
                                   start, as_of, cost, body.carrying_rate,
                                   body.stockout_penalty, body.currency_matched, forecast if model and model["status"] == "ready" else [],
                                   body.forecast_days)
        valuation_source = "entered_quote" if body.quote else "net_historical_invoice_average" if implied_unit is not None else None
        return {**result, "acquisition": acquisition, "valuation_source": valuation_source, "valuation_period": valuation_period,
                "start": day_string(start), "end": day_string(as_of), "currency": body.currency,
                "currency_matched": body.currency_matched, "forecast_days": body.forecast_days, "forecast": model, "forecast_note": note}

    @router.post("/recommendations")
    def executive_recommendations(body: BusinessRecommendationRequest, response: Response):
        response.headers["Cache-Control"] = "no-store"
        dataset = get_active(engine, body.version)
        sales = load_index(dataset, processed)
        ctx = supply_context(dataset, processed, inventory_engine=engine)
        keys = stock_scope(ctx, sales, body)
        if len(keys) > MAX_RECOMMENDATION_SERIES:
            return {"as_of": day_string(ctx.as_of), "series": len(keys), "limited": True, "rows": []}
        if body.stockout_penalty is not None and not body.currency:
            raise HTTPException(422, "Declare the currency of the stockout penalty.")
        supplier = body.supplier
        if supplier and supplier.version != body.version:
            raise HTTPException(422, "Supplier quotes must reference the active sales version.")

        classifications = {(row["product"], row["store"]): row for row in classification_report(body, sales)["rows"]}
        quotes = {(item.product, item.store): item.unit_cost for item in body.costs} if body.currency else {}
        max_day = max((ctx.assessment_day(key) for key in keys), default=ctx.as_of)
        earliest = max(sales.dates[0].toordinal(), ctx.as_of - body.lookback + 1)
        observations = defaultdict(list)
        scoped_keys = set(keys)
        for sale in sales.matching(Filters(start=date.fromordinal(earliest), end=date.fromordinal(max_day),
                                          product=body.product, store=body.store)):
            key = sale.product, sale.store
            if key in scoped_keys:
                observations[key].append(sale)
        rows = []
        defaults = PolicyDefaults()
        with Session(engine) as session:
            selections = models_for(session, dataset.version, keys, prefer_planning=True)
            for key in keys:
                selection = selections.get(key)
                flags = forecast_alerts(selection)
                as_of = ctx.assessment_day(key)
                start = max(earliest, as_of - body.lookback + 1)
                daily = observed_stock_demand(ctx, key, start)
                stock = ctx.stock(key, False)
                grade = classifications.get(key) or dict(abc=None, xyz=None, xyz_reason="insufficient_history",
                    value=None, contribution=None, cv=None, observed_days=len(daily), coverage=len(daily) / body.lookback)
                # One forecast serves the stock review, finance and advisory policy.
                span = max(body.stock_thresholds.forecast_days, (body.lead_days or 0) + review_days(grade, defaults, flags))
                values, _, model, _ = forecast_evidence(ctx, key, selection, artifacts, span)
                horizon = body.stock_thresholds.forecast_days
                usable = values if model and model["status"] == "ready" else []
                stock_model = model
                if model and model["status"] == "partial" and total_if_complete(values[:horizon], horizon) is not None:
                    stock_model = {**model, "status": "ready"}
                stock_values = values if stock_model and stock_model["status"] == "ready" else []
                review = assess_stock(stock, daily, as_of, body.lookback, body.stock_thresholds,
                                      stock_values, stock_model, quotes.get(key))
                invalid = {day for day in ctx.inventory.invalid_demand_days.get(key, ()) if start <= day <= as_of}
                scoped_sales = (sale for sale in observations[key] if start <= sale.day.toordinal() <= as_of)
                history = financial_stock_history(session, stock, ctx.inventory.snapshots.get(key, {}), start, as_of)
                finance = financial_metrics(scoped_sales, stock, history, invalid,
                                           start, as_of, quotes.get(key), None, body.stockout_penalty, False, stock_values, horizon)
                profile = profile_demand(tuple(daily), tuple(daily.values())) if daily else None
                policy = recommend_policy(grade, profile, defaults, usable, model, flags, body.lead_days,
                                          {"unit_cost": quotes.get(key)})
                comparable = compare_quotes(supplier) if supplier and (supplier.product, supplier.store) == key else None
                rows.append(recommend(key, grade, review, finance, policy, flags, comparable, body.currency, body.lead_days))
        return {"as_of": day_string(ctx.as_of), "series": len(keys), "limited": False, "rows": prioritized(rows)}

    @router.post("/model")
    def prediction(body: ExplanationRequest, response: Response):
        response.headers["Cache-Control"] = "no-store"
        dataset = get_active(engine, body.version)
        sales = load_index(dataset, processed)
        store_mapped = "store_id" in (dataset.mapping or {})
        if store_mapped and not body.store:
            raise HTTPException(422, "Select the product and store of the trained series.")
        key = body.product, body.store if store_mapped else None
        index = feature_index(uuid_path(processed, dataset.report_id, ".jsonl"))
        if key not in index.series:
            raise HTTPException(404, "No observations exist for the selected series.")
        if body.category and not any(row.store == key[1] for row in sales.matching(
                Filters(product=key[0], store=key[1], category=body.category))):
            raise HTTPException(422, "This series has no observations in the selected category.")
        with Session(engine) as session:
            run = session.get(ModelRun, str(body.run_id))
            if not run or run.dataset_version != dataset.version or (run.product, run.store) != key:
                raise HTTPException(404, "This run is unavailable for the selected active series.")
            model = next((item for item in usable_models(run) if item["model"] == body.model), None)
            if model is None:
                raise HTTPException(422, "This model has no compatible saved artifact.")
            metadata = model_metadata(run, model)
            calendar_config = run.result["configuration"]["holiday_calendar"]
            holdout = model["test_points"]
            window = run.result["windows"]["test"]
            score = model["test"]
            try:
                payload = load_artifact(uuid_path(artifacts, run.id), run, body.model, model["artifact_version"], dataset.sha256)
            except (OSError, ValueError, KeyError) as error:
                logger.warning("Could not verify artifact for explanation %s", run.id, exc_info=True)
                raise HTTPException(409, "The saved model could not be verified. Train a new run.") from error
        calendar = (HolidayCalendar(date.fromisoformat(calendar_config["start"]), date.fromisoformat(calendar_config["end"]),
                                    frozenset(date.fromisoformat(day) for day in calendar_config["holidays"]))
                    if calendar_config else None)
        series = index.series[key]
        cutoff = series.ordered[-1]
        if cutoff == date.max.toordinal():
            raise HTTPException(422, "The next day is outside the supported calendar.")
        reference_dates = series.ordered[-REFERENCE_ROWS:]
        try:
            result = explain(payload, feature_matrix(index, key, (cutoff + 1,), calendar),
                             feature_matrix(index, key, reference_dates, calendar))
        except Exception as error:
            logger.exception("Could not explain saved artifact %s/%s", body.run_id, body.model)
            raise HTTPException(409, "The artifact could not be explained in this runtime. Verify the model dependencies or retrain.") from error
        recent = [series.days[day].units for day in reference_dates if day > cutoff - 28]
        recent_mean = sum(recent) / len(recent)
        observed = [point for point in holdout if point["forecast"] is not None]
        largest = max(observed, key=lambda point: abs(point["forecast"] - point["actual"]), default=None)
        if largest is not None:
            largest = {**largest, "error": largest["forecast"] - largest["actual"]}
        return {
            **result, "product": key[0], "store": key[1], "model": metadata,
            "target_date": day_string(cutoff + 1), "cutoff": day_string(cutoff),
            "reference": {"start": day_string(reference_dates[0]), "end": day_string(reference_dates[-1]), "count": len(reference_dates)},
            "context": {"recent_days": len(recent), "recent_mean": recent_mean,
                        "difference": result["prediction"] - recent_mean if result["prediction"] is not None else None},
            "holdout": {"window": window, "metrics": score, "points": holdout, "largest_error": largest, "note": model["test_note"]},
        }

    return router
