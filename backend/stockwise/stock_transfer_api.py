"""Read-only inter-store transfer advice over active stock and forecast evidence."""
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator

from .db import utc_now
from .demand_api import get_active
from .inventory_risk import MAX_FORECAST_AGE
from .inventory_timeline import receipt_schedule, valid_units
from .purchase_invoices import CURRENCY_SCALES
from .replenishment import ORDER_LIMIT
from .replenishment_api import evidence_reader, numeric_input
from .stock_transfers import TransferSite, advise, summarize
from .supplier_models import DatasetStockMapping
from .supply import forecast_evidence, models_for, supply_context

Identifier = Annotated[str, Field(min_length=1, max_length=4096)]
Units = Annotated[int, Field(strict=True, ge=1, le=ORDER_LIMIT)]
Days = Annotated[int, Field(strict=True, ge=1, le=60)]
Cost = Annotated[Decimal, Field(ge=0, le=100_000, decimal_places=3)]


class Route(BaseModel):
    model_config = ConfigDict(extra="forbid")
    donor: Identifier
    recipient: Identifier
    transit_days: Days
    capacity: Units
    minimum: Units
    purchase_days: Days | None = None
    transfer_unit_cost: Cost | None = None
    purchase_unit_cost: Cost | None = None

    validate_cost = field_validator("transfer_unit_cost", "purchase_unit_cost", mode="before")(numeric_input)


class TransferRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Annotated[int, Field(strict=True, ge=1)]
    product: Identifier
    confirms_same_each: StrictBool
    horizon: Literal[7, 14, 30]
    service_level: Annotated[float, Field(ge=.5, le=.999)] = .95
    currency: str | None = None
    reserves: dict[Identifier, Annotated[int, Field(strict=True, ge=0, le=ORDER_LIMIT)]] = Field(
        default_factory=dict, max_length=40)
    routes: list[Route] = Field(min_length=1, max_length=20)

    validate_numbers = field_validator("service_level", "horizon", mode="before")(numeric_input)

    @model_validator(mode="after")
    def validate_routes(self):
        if not self.confirms_same_each:
            raise ValueError("Confirm that all exact store mappings refer to the same transferable product and each unit.")
        if not self.product.strip():
            raise ValueError("Use a nonblank exact product identifier.")
        pairs = set()
        for route in self.routes:
            if not route.donor.strip() or not route.recipient.strip() or route.donor == route.recipient:
                raise ValueError("Choose two distinct, nonblank exact store identifiers per route.")
            if (route.donor, route.recipient) in pairs or route.minimum > route.capacity:
                raise ValueError("Use each route only once and keep minimum quantity within capacity.")
            pairs.add((route.donor, route.recipient))
            for amount in (route.transfer_unit_cost, route.purchase_unit_cost):
                if amount is not None and (self.currency not in CURRENCY_SCALES or
                        amount != amount.quantize(Decimal(1).scaleb(-CURRENCY_SCALES[self.currency]))):
                    raise ValueError("Enter one supported currency and its permitted precision for route costs.")
        if self.currency is not None and self.currency not in CURRENCY_SCALES:
            raise ValueError("Choose a supported currency.")
        if set(self.reserves) - {store for pair in pairs for store in pair}:
            raise ValueError("Manual reserves must belong to a store in the submitted routes.")
        return self


def transfer_router(engine, processed: Path, artifacts: Path, read_only: bool):
    router = APIRouter(prefix="/api/stock-transfers", tags=["Stock transfer advice"])

    @router.post("")
    def report(body: TransferRequest, response: Response):
        response.headers["Cache-Control"] = "no-store"
        if read_only:
            raise HTTPException(403, "Transfer advice is unavailable in the public demo.")
        with evidence_reader(engine) as reader:
            dataset = get_active(engine, body.version, reader=reader)
            ctx = supply_context(dataset, processed, inventory_engine=engine, reader=reader)
            stores = sorted({store for route in body.routes for store in (route.donor, route.recipient)})
            keys = [(body.product, store) for store in stores]
            selected = models_for(reader, dataset.version, keys, prefer_planning=True)
            mapped = {store: reader.get(DatasetStockMapping, (dataset.version, body.product, store)) for store in stores}
            usable = [key for key in keys if mapped[key[1]] is not None and key in ctx.index.series]
            as_of = max((ctx.assessment_day(key) for key in usable), default=ctx.as_of)
            today = utc_now().date().toordinal()
            sites, evidence = {}, []
            for key in keys:
                store = key[1]
                stock = ctx.stock(key, False)
                details = {"store": store, "stock": stock, "reason": None}
                evidence.append(details)
                if key not in usable:
                    details["reason"] = "No exact product/store forecast series and persistent stock mapping."
                elif ctx.assessment_day(key) != as_of:
                    details["reason"] = "Stock assessment dates differ across the selected inventory sources."
                elif not 0 <= today - as_of <= MAX_FORECAST_AGE:
                    details["reason"] = "Stock assessment date is stale or in the future."
                elif stock["source_kind"] == "simulated" or stock["provenance"] != "observed" or not valid_units(stock["units"]):
                    details["reason"] = stock["reason"] if stock["source_kind"] != "simulated" else "Simulated stock cannot support transfer advice."
                else:
                    forecast, _, model, note = forecast_evidence(
                        ctx, key, selected.get(key), artifacts, body.horizon,
                        None if store in body.reserves else ((body.horizon,), body.service_level))
                    details["forecast_note"] = note
                    calibration = (model or {}).get("safety_calibration", {}).get(body.horizon) or {}
                    reserve = body.reserves.get(store, calibration.get("units"))
                    receipts, inbound_note = receipt_schedule(stock, as_of, body.horizon)
                    details.update(reserve=reserve, reserve_source="manual" if store in body.reserves else "calibrated",
                                   inbound_note=inbound_note, model=model)
                    if not model or model["status"] != "ready":
                        details["reason"] = "A current, complete verified forecast is required."
                    elif not valid_units(reserve):
                        details["reason"] = "Calibrated safety stock is unavailable. Enter an explicit reserve for this store."
                    else:
                        site = TransferSite(stock["units"], forecast, receipts, reserve)
                        if site.complete():
                            sites[store] = site
                            details["unmet"], details["reserve_gap"] = summarize(site.timeline(), reserve)
                        else:
                            details["reason"] = "Inventory projections are incomplete or outside safe limits."

            routes = [row for row in body.routes if mapped[row.donor] and mapped[row.recipient]
                      and mapped[row.donor].stock_item_id != mapped[row.recipient].stock_item_id]
            rows = advise(sites, routes)
            money = ("transfer_cost", "purchase_cost", "estimated_savings")
            for row in rows:
                row["arrival_date"] = date.fromordinal(as_of + row["transit_days"]).isoformat()
                row["purchase_arrival_date"] = (date.fromordinal(as_of + row["purchase_days"]).isoformat()
                                                if row["purchase_days"] is not None and
                                                as_of + row["purchase_days"] <= date.max.toordinal() else None)
                for field in money:
                    if row[field] is not None:
                        row[field] = format(row[field], "f")
            return {"product": body.product, "as_of": date.fromordinal(as_of), "currency": body.currency,
                    "horizon": body.horizon, "rows": rows, "sites": evidence}

    return router
