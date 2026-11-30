import re
import unicodedata
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from .demand_api import get_active
from .features import Key
from .forecasting import day_string
from .replenishment import ORDER_LIMIT, finalize, money_cents, product_policy
from .supply import MAX_SERIES, forecast_evidence, models_for, supply_context


MAX_UNIT_COST = 100_000
PAIR_SEPARATOR = re.compile(r"\s*[,/|;:·]\s*|\s+[-–—]\s+|\s+")


def normalize_identifier(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def scope_pairs(value: str) -> Iterator[tuple[str, str]]:
    for separator in PAIR_SEPARATOR.finditer(value):
        yield value[:separator.start()], value[separator.end():]


def matching_plan_keys(keys: list[Key], scope: str) -> list[Key]:
    query = normalize_identifier(scope)
    if not query:
        return keys
    # Prefer explicitly spelled IDs if the dataset contains variants that normalize alike.
    raw_matches = set(keys).intersection(scope_pairs(scope.strip()))
    if len(raw_matches) > 1:
        raise HTTPException(422, "This scope identifies multiple pairs. Enter the exact product ID and store ID separated by |.")
    if raw_matches:
        return [key for key in keys if key in raw_matches]
    normalized = [(key, normalize_identifier(key[0]), normalize_identifier(key[1]) if key[1] is not None else None)
                  for key in keys]
    pair_matches = {(product, store) for _, product, store in normalized}.intersection(scope_pairs(query))
    if pair_matches:
        matches = [key for key, product, store in normalized if (product, store) in pair_matches]
        if len(matches) > 1:
            raise HTTPException(422, "This scope identifies multiple pairs. Enter the exact product ID and store ID separated by |.")
        return matches
    exact_ids = [key for key, product, store in normalized if query in (product, store)]
    if exact_ids:
        return exact_ids
    return [key for key, product, store in normalized if query in product or (store is not None and query in store)]


class ItemSettings(BaseModel):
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

    @model_validator(mode="after")
    def complete_inbound(self):
        if (self.inbound_units is None) != (self.inbound_day is None):
            raise ValueError("Enter both confirmed inbound units and the arrival day.")
        return self


class PlanRequest(BaseModel):
    version: int = Field(ge=1)
    scope: str = Field("", max_length=4096)
    lead_days: int = Field(ge=1, le=30)
    review_days: int = Field(ge=1, le=30)
    service_level: float = Field(ge=.5, le=.999)
    budget: Decimal | None = Field(None, ge=0, le=1_000_000_000, decimal_places=2)
    estimate_stock: bool = False
    use_price_proxy: bool = False
    items: list[ItemSettings] = Field(default_factory=list, max_length=MAX_SERIES)

    @model_validator(mode="after")
    def unique_series(self):
        if len({(row.product, row.store) for row in self.items}) != len(self.items):
            raise ValueError("Each product and store may have only one settings entry.")
        return self


def cost_for(item, series, as_of, proxy: bool):
    if item and item.unit_cost is not None:
        return {"cents": money_cents(item.unit_cost), "source": "configured", "date": None}
    if proxy and series:
        day = series.latest_at(as_of)
        price = series.days[day].business[0] if day is not None else None
        if price is not None and 0 < money_cents(price) <= MAX_UNIT_COST * 100:
            return {"cents": money_cents(price), "source": "selling_price_proxy", "date": day_string(day)}
    return {"cents": None, "source": "unavailable", "date": None}


def replenishment_router(engine: Engine, processed: Path, artifacts: Path) -> APIRouter:
    router = APIRouter(prefix="/api/replenishment", tags=["Replenishment"])

    @router.get("")
    def catalog(response: Response):
        response.headers["Cache-Control"] = "no-store"
        dataset = get_active(engine)
        return {"dataset": supply_context(dataset, processed, inventory_engine=engine).metadata() if dataset is not None else None}

    @router.post("")
    def plan(body: PlanRequest, response: Response):
        response.headers["Cache-Control"] = "no-store"
        dataset = get_active(engine, body.version)
        ctx = supply_context(dataset, processed, inventory_engine=engine)
        keys = matching_plan_keys(ctx.keys(""), body.scope)
        overview = {"dataset": ctx.metadata(), "matching_series": len(keys), "max_series": MAX_SERIES,
                    "assumptions": body.model_dump(mode="json", exclude={"items", "version"})}
        if len(keys) > MAX_SERIES:
            return {**overview, "limited": True, "rows": [], "summary": None}
        item_settings = {(item.product, item.store): item for item in body.items}
        if set(item_settings).difference(keys):
            raise HTTPException(422, "Item settings must refer to a product and store in the current scope.")
        with Session(engine) as session:
            selections = models_for(session, dataset.version, keys, prefer_planning=True)
        rows = []
        for key in keys:
            item = item_settings.get(key)
            settings = item.model_dump(mode="json", exclude={"product", "store"}, exclude_none=True) if item else {}
            stock = ctx.stock(key, body.estimate_stock)
            inbound_source = "planner" if "inbound_units" in settings else None
            if stock["units"] is not None and not inbound_source and stock["inbound_units"] and stock["arrival_date"]:
                days = date.fromisoformat(stock["arrival_date"]).toordinal() - ctx.as_of
                if 1 <= days <= body.lead_days:
                    settings.update(inbound_units=stock["inbound_units"], inbound_day=days)
                    inbound_source = stock["source_kind"]
            forecast, errors, model, forecast_note = forecast_evidence(
                ctx, key, selections.get(key), artifacts, body.lead_days + body.review_days,
            )
            cost = cost_for(item, ctx.index.series.get(key), ctx.as_of, body.use_price_proxy)
            row = product_policy(stock, forecast, errors, body.lead_days, body.review_days, body.service_level, settings, cost)
            rows.append({**row, "product": key[0], "store": key[1], "stock": stock,
                         "forecast_model": model, "forecast_note": forecast_note, "inbound_source": inbound_source})
        rows.sort(key=lambda row: (not bool(row["suggested_units"]), -(row["priority"] or 0), row["product"], row["store"] or ""))
        summary = finalize(rows, money_cents(body.budget) if body.budget is not None else None)
        return {**overview, "limited": False, "rows": rows, "summary": summary}

    return router


