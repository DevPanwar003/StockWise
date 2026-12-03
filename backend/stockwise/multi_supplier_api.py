"""Read-only multi-supplier quotes, commitments and allocation evidence."""
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Annotated, Literal
from types import SimpleNamespace
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .db import utc_now
from .demand_api import get_active
from .inventory_risk import MAX_FORECAST_AGE
from .inventory_timeline import receipt_schedule, valid_units
from .ledger import outstanding_orders
from .multi_supplier_allocation import MAX_SUPPLIERS, Offer, allocate_suppliers, outcome, replay
from .purchase_invoices import CURRENCY_SCALES
from .replenishment import ORDER_LIMIT, supplier_order_bounds
from .replenishment_api import evidence_reader, numeric_input
from .supplier_api import terms_data
from .supplier_models import DatasetStockMapping, StockItem, Supplier, SupplierItem
from .supplier_performance import MAX_LINES, Evidence, bucket_lines, delivery, invoice_evidence, ledger_receipts, utc_day
from .supply import forecast_evidence, models_for, supply_context

Identifier = Annotated[str, Field(min_length=1, max_length=4096)]
Quantity = Annotated[int, Field(strict=True, ge=0, le=ORDER_LIMIT)]
MIN_RELIABILITY_LINES = 5
MAX_QUOTE_AGE = 30


class QuoteSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    term_id: UUID
    quote_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    verified_on: date
    capacity: Quantity
    manual_units: Quantity | None = None
    arrival_date: date | None = None

    @field_validator("verified_on", "arrival_date", mode="before")
    @classmethod
    def iso_dates(cls, value):
        if value is not None and (not isinstance(value, str) or len(value) != 10):
            raise ValueError("Use a YYYY-MM-DD date.")
        return value


class MultiSupplierRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Annotated[int, Field(strict=True, ge=1)]
    product: Identifier
    store: Identifier | None = None
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    horizon: Literal[7, 14, 30]
    budget: Decimal = Field(ge=0, le=1_000_000_000, decimal_places=3)
    ending_reserve: Quantity = 0
    minimum_otif: float | None = Field(None, strict=True, ge=0, le=1)
    quotes: list[QuoteSelection] = Field(min_length=1, max_length=MAX_SUPPLIERS)

    validate_numbers = field_validator("budget", "minimum_otif", "horizon", mode="before")(numeric_input)

    @model_validator(mode="after")
    def compatible(self):
        if self.currency not in CURRENCY_SCALES:
            raise ValueError("Choose a supported currency.")
        if self.budget != self.budget.quantize(Decimal(1).scaleb(-CURRENCY_SCALES[self.currency])):
            raise ValueError("Budget precision must match the planning currency.")
        if len({x.term_id for x in self.quotes}) != len(self.quotes):
            raise ValueError("Choose each supplier quote only once.")
        return self


def history(reader, body, end):
    # Restrict evidence to the exact item, currency and a trailing issued-order cohort.
    cutoff = datetime.combine(end + timedelta(days=1), time.min, timezone.utc)
    scope = SimpleNamespace(version=body.version, product=body.product, store=body.store,
                            storeless=body.store is None, supplier_id=None, currency=body.currency,
                            start=end - timedelta(days=179))
    scoped = bucket_lines(reader, scope, cutoff)
    if len(scoped) > MAX_LINES:
        return {}, "The exact historical cohort exceeds the review limit."
    lines = {line.id: (line, supplier) for _, line, supplier, _, _ in scoped}
    receipts, accepted = ledger_receipts(reader, lines, cutoff, end)
    result = defaultdict(Evidence)
    for order, line, supplier, issued, cancelled in scoped:
        delivery(result[supplier.id], order, line, utc_day(issued), utc_day(cancelled) if cancelled else None,
                 receipts.get(line.id, ()), end)
    invoice_evidence(reader, lines, accepted, cutoff, False, result)
    return result, None


def select_offers(reader, body, mapping, today, as_of, evidence, *, delay=0):
    scale = 10 ** CURRENCY_SCALES[body.currency]
    fmt = lambda amount: format(Decimal(amount) / scale, f".{CURRENCY_SCALES[body.currency]}f")
    offers, info, suppliers = [], [], set()
    manual_rejected = False
    item = reader.get(StockItem, mapping.stock_item_id)
    for requested in body.quotes:
        term = reader.get(SupplierItem, str(requested.term_id))
        supplier = reader.get(Supplier, term.supplier_id) if term and term.stock_item_id == item.id else None
        info_row = {"term_id": str(requested.term_id), "supplier": supplier.name if supplier else None,
                    "status": "eligible", "reason": None}
        info.append(info_row)
        if supplier is None or term.archived or supplier.archived or term.unit != "each" or term.currency != body.currency:
            reason = "Quote is unavailable for this exact item, unit or currency."
        elif supplier.id in suppliers:
            return [], info, True, "Choose one quote per supplier for this exact item."
        else:
            suppliers.add(supplier.id)
            reason = None
        if reason is None and (terms_data(term, item, supplier)["quote_revision"] != requested.quote_revision
                               or not 0 <= (today - requested.verified_on).days <= MAX_QUOTE_AGE):
            reason = "Quote changed or its confirmation is missing, stale, or future-dated."
        if reason is None and (term.unit_cost is None or term.unit_cost * scale != int(term.unit_cost * scale)):
            reason = "No supported saved purchase quote is available in this currency."
        if reason is None:
            stats = evidence.get(supplier.id)
            due = stats.due if stats else 0
            otif = stats.otif / due if due >= MIN_RELIABILITY_LINES else None
            actual = (format(stats.invoiced / stats.invoiced_units, ".3f")
                      if stats and stats.invoiced_units > 0 else None)
            info_row.update(otif=otif, due_lines=due, actual_invoiced_unit_price=actual,
                            quoted_unit_price=fmt(int(term.unit_cost * scale)))
            if body.minimum_otif is not None and (otif is None or otif < body.minimum_otif):
                reason = "Supplier fails the requested OTIF evidence or minimum reliability threshold."
        arrival = requested.arrival_date
        if reason is None and arrival is None and term.lead_days is not None:
            arrival = today + timedelta(days=term.lead_days)
        if arrival is not None:
            arrival = arrival + timedelta(days=delay) if arrival.toordinal() + delay <= date.max.toordinal() else None
        if reason is None and (arrival is None or arrival <= today or arrival.toordinal() - as_of > body.horizon):
            reason = "No confirmed or quoted arrival falls within the planning horizon."
        if reason is not None:
            info_row.update(status="ineligible", reason=reason)
            manual_rejected |= bool(requested.manual_units)
            continue
        cap = min(requested.capacity, term.max_order if term.max_order is not None else ORDER_LIMIT)
        minimum, maximum = supplier_order_bounds(term.pack_size, term.minimum_order, cap)
        offer = Offer(str(requested.term_id), term.pack_size, minimum // term.pack_size,
                      maximum // term.pack_size, int(term.unit_cost * scale),
                      arrival.toordinal() - as_of, requested.manual_units, supplier.name)
        if maximum < minimum:
            info_row.update(status="ineligible", reason="Capacity or maximum cannot satisfy pack size and MOQ.")
            manual_rejected |= bool(requested.manual_units)
            continue
        info_row.update(arrival_date=arrival.isoformat(), arrival_source="confirmed input" if requested.arrival_date else "quoted lead")
        offers.append(offer)

    return offers, info, manual_rejected, None


def multi_supplier_router(engine, processed, artifacts, read_only):
    router = APIRouter(prefix="/api/multi-supplier", tags=["Multi-supplier advice"])

    @router.post("")
    def report(body: MultiSupplierRequest, response: Response):
        response.headers["Cache-Control"] = "no-store"
        if read_only:
            raise HTTPException(403, "Supplier allocation is unavailable in the public demo.")
        with evidence_reader(engine) as reader:
            dataset = get_active(engine, body.version, reader=reader)
            key = body.product, body.store
            mapping = reader.get(DatasetStockMapping, (dataset.version, body.product, body.store or ""))
            base = {"status": "unavailable", "rows": [], "offers": [], "currency": body.currency}
            if mapping is None:
                return {**base, "reason": "An exact persistent product/store mapping is required."}
            ctx = supply_context(dataset, processed, inventory_engine=engine, reader=reader)
            as_of = ctx.assessment_day(key)
            today = utc_now().date()
            stock = ctx.stock(key, False)
            if (stock["source_kind"] == "simulated" or stock["provenance"] != "observed"
                    or not valid_units(stock["units"]) or not 0 <= today.toordinal() - as_of <= MAX_FORECAST_AGE):
                return {**base, "reason": "Current observed stock is unavailable, stale, or simulated."}
            orders = outstanding_orders(reader, [mapping.stock_item_id])[mapping.stock_item_id]
            if orders and stock["source_kind"] != "ledger":
                return {**base, "reason": "Snapshot inbound cannot be reconciled to open purchase orders for this item."}
            if any(date.fromisoformat(order["date"]) <= today for order in orders):
                return {**base, "reason": "Due or overdue open purchase orders require reconciled delivery evidence."}
            inbound, note = receipt_schedule(stock, as_of, body.horizon)
            if note and (stock["source_kind"] == "ledger" or note != "Confirmed inbound arrives outside the planning window."):
                return {**base, "reason": note}
            choice = models_for(reader, dataset.version, [key], prefer_planning=True).get(key)
            forecast, _, model, forecast_note = forecast_evidence(ctx, key, choice, artifacts, body.horizon)
            if not model or model["status"] != "ready":
                return {**base, "reason": forecast_note}
            evidence, history_note = history(reader, body, today)
            base.update(as_of=date.fromordinal(as_of).isoformat(), stock_source=stock["source_kind"],
                        forecast=model, history_note=history_note, confirmed_inbound=sum(inbound.values()),
                        open_purchase_order_lines=len(orders))
            scale = 10 ** CURRENCY_SCALES[body.currency]
            budget = int(body.budget * scale)
            fmt = lambda amount: format(Decimal(amount) / scale, f".{CURRENCY_SCALES[body.currency]}f")
            offers, info, manual_rejected, problem = select_offers(reader, body, mapping, today, as_of, evidence)
            if problem:
                return {**base, "status": "infeasible", "reason": problem}
            base["offers"] = info
            if manual_rejected:
                return {**base, "status": "manual_infeasible", "reason": "An explicit manual commitment uses an ineligible quote."}
            if not offers:
                return {**base, "reason": "No eligible saved quotes remain for this series."}
            quantities, status = allocate_suppliers(stock["units"], forecast, inbound, offers, budget, body.ending_reserve)
            if quantities is None:
                return {**base, "status": status, "reason": "No independently verified allocation is available."}
            selected = {row["term_id"]: row for row in info}
            rows = [{**selected[offer.key], "quantity": qty, "manual": offer.manual is not None,
                     "quoted_total": fmt(offer.unit_price * qty)}
                    for offer, qty in zip(offers, quantities, strict=True) if qty]
            spent = sum(offer.unit_price * qty for offer, qty in zip(offers, quantities, strict=True))
            timeline = replay(stock["units"], forecast, inbound, offers, quantities)
            return {**base, "status": status, "rows": rows, "quoted_total": fmt(spent),
                    "remaining_budget": fmt(budget - spent), "projected_shortage": outcome(timeline),
                    "baseline_shortage": outcome(replay(stock["units"], forecast, inbound, [], [])),
                    "ending_stock": timeline[-1].ending}

    return router
