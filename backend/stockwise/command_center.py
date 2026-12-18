"""Bounded exact-scope overview built from existing planning evidence."""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from math import fsum

from fastapi import APIRouter, HTTPException, Response
from sqlalchemy import select

from .acquisition_cost import acquisition_cost
from .business_recommendations import prioritized, recommend
from .db import utc_now
from .demand import Filters
from .demand_api import get_active, load_index
from .financial_intelligence import financial_metrics
from .forecasting import day_string
from .forecast_monitoring import demand_drift
from .inventory_risk import MAX_FORECAST_AGE
from .inventory_timeline import receipt_schedule, simulate_inventory, snapshot_receipt, stock_events, valid_units
from .insights_api import forecast_alerts, forecast_signals, observed_stock_demand
from .ledger import outstanding_orders
from .purchase_invoices import CURRENCY_SCALES
from .purchase_models import PurchaseOrder, PurchaseOrderLine
from .replenishment_api import evidence_reader
from .replenishment_export import digest
from .replenishment import ORDER_LIMIT, total_if_complete
from .stock_review import StockThresholds, assess_stock
from .supplier_models import DatasetStockMapping
from .supply import forecast_evidence, models_for, supply_context

LIMIT = 20
HORIZON = 30


class DashboardRequest(Filters):
    currency: str | None = None
    confirmed_sales_currency: bool = False


def total(values):
    known = [value for value in values if value is not None]
    return {"value": fsum(known) if known and len(known) == len(values) else None,
            "covered": len(known), "series": len(values)}


def purchase_status(reader, version, keys, today):
    mappings = reader.scalars(select(DatasetStockMapping).where(DatasetStockMapping.dataset_version == version)).all()
    ids = {row.stock_item_id: (row.product, row.store_key or None) for row in mappings
           if (row.product, row.store_key or None) in keys}
    schedules = outstanding_orders(reader, list(ids)) if ids else {}
    outstanding = {entry["line_id"]: entry for entries in schedules.values() for entry in entries}
    details, order_ids = [], set()
    costs = defaultdict(Decimal)
    if outstanding:
        lines = reader.execute(select(PurchaseOrderLine, PurchaseOrder)
            .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.order_id)
            .where(PurchaseOrderLine.id.in_(outstanding))).all()
        for line, order in lines:
            order_ids.add(order.id)
            remaining = outstanding[line.id]
            costs[order.currency] += line.unit_cost * remaining["units"]
            if line.promised_date < today:
                product, store = ids[line.stock_item_id]
                details.append({"order": order.order_number, "product": product, "store": store,
                                "promised_date": remaining["date"], "units": remaining["units"]})
    details.sort(key=lambda row: (row["promised_date"], row["order"], row["product"], row["store"] or ""))
    return {"orders": len(order_ids) if ids else None, "mapped": len(ids), "overdue": len(details),
            "delays": details[:20],
            "outstanding_costs": {code: str(value) for code, value in sorted(costs.items())}
            if len(ids) == len(keys) else None}, schedules, {key: stock_id for stock_id, key in ids.items()}


def exposure_receipts(stock, orders, as_of, today):
    if stock["source_kind"] == "ledger":
        receipts, note = receipt_schedule(stock, as_of, HORIZON)
        return receipts, note, False

    quantity = stock.get("inbound_units")
    arrival = stock.get("arrival_date")
    if quantity is not None and not valid_units(quantity, ORDER_LIMIT):
        return None, "Snapshot inbound quantity is outside the supported range.", False
    if quantity is None and arrival:
        return None, "Snapshot inbound has a date but its quantity is unknown.", False
    day, note = snapshot_receipt(stock, as_of, date.max.toordinal() - as_of)
    if note:
        return None, note, False
    if day is not None and orders:
        # The snapshot carries no order line identifier. A match in date and units
        # cannot establish whether these are the same shipment.
        return None, "Snapshot inbound cannot be reconciled with open orders for this item.", True
    if day is not None:
        return ({day: quantity} if day <= HORIZON else {}), None, False

    receipts = {}
    for line in orders:
        units = line["units"]
        arrival_day = date.fromisoformat(line["date"]).toordinal()
        if not valid_units(units) or arrival_day <= max(as_of, today):
            return None, "An open purchase order needs a verified quantity and future delivery date.", False
        offset = arrival_day - as_of
        if offset <= HORIZON:
            receipts[offset] = receipts.get(offset, 0) + units
    return receipts, None, False


def command_router(engine, processed, artifacts, read_only):
    router = APIRouter(prefix="/api/command-center", tags=["Business Command Center"])

    @router.post("")
    def dashboard(body: DashboardRequest, response: Response):
        response.headers["Cache-Control"] = "no-store"
        with evidence_reader(engine) as reader:
            report = dashboard_report(body, reader, engine, processed, artifacts, read_only)
            if report.get("dataset") and not read_only:
                from .alert_api import summary

                from .decision_service import pending_count

                version = report["dataset"]["version"]
                report["alerts"] = summary(reader, version, body.product, body.store)
                report["pending_decisions"] = pending_count(reader, version, body.product, body.store, utc_now())
            return report

    return router


def dashboard_report(body, reader, engine, processed, artifacts, read_only, live_monitoring=False, decision_evidence=False, include_forecast_quality=False):
    if body.currency is not None and body.currency not in CURRENCY_SCALES:
        raise HTTPException(422, "Choose a supported currency.")
    if body.confirmed_sales_currency and not body.currency:
        raise HTTPException(422, "Declare the recorded sales currency.")
    dataset = get_active(engine, reader=reader)
    if dataset is None:
        return {"dataset": None}
    sales = load_index(dataset, processed)
    ctx = supply_context(dataset, processed, inventory_engine=engine, reader=reader)
    keys = [key for key in ctx.keys("") if (body.product is None or key[0] == body.product)
            and ((body.store is None and not decision_evidence) or key[1] == body.store)]
    overview = {"dataset": ctx.metadata(), "series": len(keys), "limit": LIMIT,
                "sales_coverage": {"start": sales.dates[0], "end": sales.dates[-1],
                                   "records": len(sales.dates), "observed_days": len(set(sales.dates))}}
    if len(keys) > LIMIT or not keys:
        return {**overview, "limited": len(keys) > LIMIT}
    end = body.end or sales.dates[-1]
    start = body.start or end - timedelta(days=min(29, end.toordinal() - 1))
    if start > end or (end - start).days >= 366:
        raise HTTPException(422, "Choose an inclusive sales period of at most 366 days.")
    observations = defaultdict(list)
    for row in sales.matching(Filters(start=start, end=end, product=body.product, store=body.store)):
        observations[row.product, row.store].append(row)
    models = models_for(reader, dataset.version, keys, prefer_planning=True)
    today = utc_now().date()
    purchasing, schedules, mapping = (purchase_status(reader, dataset.version, set(keys), today)
                                      if not read_only else (None, {}, {}))
    metrics = defaultdict(list)
    rows, advice, outlook = [], [], []
    for key in keys:
        as_of = ctx.assessment_day(key)
        stock = ctx.stock(key, False)
        forecast, _, model, note = forecast_evidence(ctx, key, models.get(key), artifacts, HORIZON)
        usable = forecast if model and model["status"] == "ready" else []
        projected = total_if_complete(usable, HORIZON)
        outlook.append((as_of, usable))
        invalid = ctx.inventory.invalid_demand_days.get(key, set())
        _, unit_cost = (acquisition_cost(reader, dataset.version, key, body.currency, max(1, as_of - 179), as_of)
                        if body.currency and not read_only and stock["source_kind"] != "simulated" else (None, None))
        orders = schedules.get(mapping.get(key), ())
        receipts, inbound_note, overlap = exposure_receipts(stock, orders, as_of, today.toordinal())
        finance = financial_metrics(observations[key], stock, {},
            {day for day in invalid if start.toordinal() <= day <= end.toordinal()},
            start.toordinal(), end.toordinal(), unit_cost, None, None, False, [], HORIZON)
        timeline = (simulate_inventory(stock["units"], usable[:HORIZON], receipts=receipts)
                    if stock["provenance"] == "observed" and receipts is not None else [])
        unmet = fsum(day.unmet for day in timeline) if len(timeline) == HORIZON else None
        first_unmet = stock_events(timeline)[1] if unmet is not None else None

        observed = observed_stock_demand(ctx, key, max(1, as_of - 89))
        review = assess_stock(stock, observed, as_of, 90, StockThresholds(), usable, model, unit_cost)
        signals = forecast_alerts(models.get(key))
        monitoring = forecast_signals(models.get(key))
        demand_as_of = None
        if live_monitoring:
            demand_as_of = max(observed) if observed else None
            monitoring.update(demand_drift(tuple(observed), tuple(observed.values()), demand_as_of or as_of))
        for name, value in {
            "recorded_revenue": finance["recorded_revenue"] if body.confirmed_sales_currency else None,
            "inventory_value": finance["current_inventory_value"],
            "stockout_exposure": unmet, "excess_stock": review["excess_units"],
            "blocked_capital": review["blocked_capital"], "forecast_units": projected,
        }.items():
            metrics[name].append(value)
        if today.toordinal() - as_of > MAX_FORECAST_AGE:
            review["notes"].append("Historical assessment is stale for live decisions.")
        if inbound_note:
            review["notes"].append(inbound_note)
        rows.append({"product": key[0], "store": key[1], "stock": stock["units"], "stock_source": stock["source_kind"],
                     "stock_date": stock["source_date"], "assessment_date": day_string(as_of),
                     "forecast_origin": model["origin"] if model else None, "forecast_note": note,
                     "unmet": unmet, "excess": review["excess_units"],
                     "signals": signals, "warnings": review["notes"], "monitoring": monitoring,
                     **({"demand_observed_through": day_string(demand_as_of)} if demand_as_of else {}),
                     "flags": review["flags"], "dead_evidence": stock["units"] == 0 or all(day in observed for day in range(as_of - 59, as_of + 1)),
                     "first_unmet_day": first_unmet, "stock_observed": stock["provenance"] == "observed",
                     "forecast_ready": projected is not None, "purchasing_overlap": overlap if key in mapping else None,
                     "overdue_days": max(((today - date.fromisoformat(line["date"])).days
                         for line in schedules.get(mapping.get(key), [])), default=0) if key in mapping else None})
        if include_forecast_quality:
            rows[-1]["forecast_quality"] = model
        if decision_evidence:
            rows[-1]["supply_revision"] = digest({
                "dataset": dataset.sha256,
                "stock": {field: stock.get(field) for field in (
                    "ledger_revision", "ledger_stock_item_id", "source_snapshot_id", "source_date", "source_kind", "units", "inbound_units", "arrival_date")},
                "snapshot_id": ctx.snapshot.id if ctx.snapshot and stock.get("source_kind") != "ledger" else None,
                "stock_item": mapping.get(key),
                "forecast": model,
                "daily": usable,
                "commitments": [[item["line_id"], item["order_revision"], item["date"], str(item["units"])]
                                for item in schedules.get(mapping.get(key), [])],
            })
        exposure = {"forecast_unmet_units": unmet, "first_unmet_day": first_unmet, "estimated_stockout_cost": None}
        finding = recommend(key, {"abc": None, "xyz": None}, review, exposure,
            {"monitoring_priority": None, "review_days": None, "warnings": []}, signals, None, body.currency, None)
        if finding and finding["impact"] and finding["topic"] == "excess":
            finding["impact"]["kind"] = "invoice_cost_estimate_of_excess"
        advice.append(finding)
    dates = {day for day, _ in outlook}
    trend = ([{"date": day_string(outlook[0][0] + i + 1), "units": fsum(values[i] for _, values in outlook)}
              for i in range(HORIZON)] if len(dates) == 1 and all(len(values) == HORIZON for _, values in outlook) else [])
    return {**overview, "limited": False, "start": start, "end": end, "currency": body.currency,
            "metrics": {name: total(values) for name, values in metrics.items()}, "purchasing": purchasing,
            "outlook": trend, "rows": rows, "recommendations": prioritized(advice)}
