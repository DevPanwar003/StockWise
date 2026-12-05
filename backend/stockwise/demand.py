"""Demand exploration over the immutable normalized artifact of an active version."""
import calendar
import json
import math
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path
from statistics import fmean, pstdev
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from .artifact_paths import open_artifact
from .profiling import quantile

Grain = Literal["day", "week", "month"]
Dimension = Literal["store", "product", "category"]
TREND_PAGE_SIZE = 120
RANK_LIMIT = 8


class Filters(BaseModel):
    start: date | None = None
    end: date | None = None
    store: str | None = Field(None, max_length=4096)
    product: str | None = Field(None, max_length=4096)
    category: str | None = Field(None, max_length=4096)

    @model_validator(mode="after")
    def date_order(self):
        if self.start and self.end and self.start > self.end:
            raise ValueError("Start date must be on or before the end date.")
        return self


class ReportRequest(Filters):
    grain: Grain = "day"
    older: int = Field(0, ge=0)


class RowsRequest(Filters):
    offset: int = Field(0, ge=0)
    limit: int = Field(25, ge=1, le=100)
    version: int = Field(ge=1)
    start_for_rows: date | None = None
    end_for_rows: date | None = None

    @model_validator(mode="after")
    def drill_date_order(self):
        if self.start_for_rows and self.end_for_rows and self.start_for_rows > self.end_for_rows:
            raise ValueError("Inspection start must be on or before the end date.")
        return self


class OptionsRequest(Filters):
    dimension: Dimension
    query: str = Field("", max_length=4096)
    offset: int = Field(0, ge=0)
    version: int = Field(ge=1)


@dataclass(frozen=True, slots=True)
class Sale:
    record: int
    day: date
    product: str
    units: float
    store: str | None
    category: str | None
    price: float | None
    promotion: bool | None = None
    discount: float | None = None

    def as_record(self) -> dict:
        return {
            "record": self.record, "date": self.day, "product": self.product, "units": self.units,
            "store": self.store, "category": self.category, "price": self.price,
            "revenue": self.units * self.price if self.price is not None else None,
        }


@dataclass(frozen=True, slots=True)
class SalesIndex:
    rows: tuple[Sale, ...]
    dates: tuple[date, ...]
    excluded: int

    def bounds(self, filters: Filters) -> tuple[date, date]:
        return filters.start or self.dates[0], filters.end or self.dates[-1]

    def matching(self, filters: Filters, except_dimension: Dimension | None = None):
        start, end = self.bounds(filters)
        low, high = bisect_left(self.dates, start), bisect_right(self.dates, end)
        dimensions = tuple((key, getattr(filters, key)) for key in ("store", "product", "category")
                           if key != except_dimension and getattr(filters, key) is not None)
        for index in range(low, high):
            row = self.rows[index]
            if all(getattr(row, key) == value for key, value in dimensions):
                yield row


@lru_cache(maxsize=2)
def index_sales(path: Path) -> SalesIndex:
    rows = []
    excluded = 0
    with open_artifact(path, encoding="utf-8") as source:
        for line in source:
            value = json.loads(line)
            if any(value[key] is None for key in ("date", "product_id", "units_sold")):
                excluded += 1
                continue
            rows.append(Sale(
                value["record"], date.fromisoformat(value["date"]), value["product_id"], value["units_sold"],
                value.get("store_id"), value.get("category"), value.get("price"), value.get("promotion"), value.get("discount"),
            ))
    rows.sort(key=lambda row: (row.day, row.record))
    if not rows:
        raise ValueError("An active dataset must contain valid sales records.")
    return SalesIndex(tuple(rows), tuple(row.day for row in rows), excluded)


@dataclass(slots=True)
class Totals:
    units: float = 0
    revenue: float = 0
    records: int = 0
    priced: int = 0

    def collect(self, row: Sale):
        self.units += row.units
        self.records += 1
        if row.price is not None:
            self.revenue += row.units * row.price
            self.priced += 1

    def merge(self, other: "Totals"):
        self.units += other.units
        self.revenue += other.revenue
        self.records += other.records
        self.priced += other.priced

    def serialize(self) -> dict:
        return {"units": self.units, "revenue": self.revenue if self.priced else None,
                "records": self.records, "priced_records": self.priced}


def period_index(day: date, grain: Grain) -> int:
    if grain == "day":
        return day.toordinal()
    if grain == "week":
        return (day.toordinal() - 1) // 7  # Ordinal day 1 is Monday.
    return (day.year - 1) * 12 + day.month - 1


def period_bounds(index: int, grain: Grain) -> tuple[date, date]:
    if grain == "day":
        start = date.fromordinal(index)
        return start, start
    if grain == "week":
        monday = index * 7 + 1
        return date.fromordinal(monday), date.fromordinal(min(monday + 6, date.max.toordinal()))
    year, month = divmod(index, 12)
    year, month = year + 1, month + 1
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def sales_trend(days: dict[date, Totals], start: date, end: date, grain: Grain, older: int) -> dict:
    if start > end:
        return {"points": [], "older": 0, "pages": 0}
    first, last = period_index(start, grain), period_index(end, grain)
    pages = (last - first) // TREND_PAGE_SIZE + 1
    older = min(older, pages - 1)
    upper = last - older * TREND_PAGE_SIZE
    lower = max(first, upper - TREND_PAGE_SIZE + 1)
    buckets: dict[int, Totals] = defaultdict(Totals)
    coverage: dict[int, int] = defaultdict(int)
    for day, totals in days.items():
        key = period_index(day, grain)
        if lower <= key <= upper:
            buckets[key].merge(totals)
            coverage[key] += 1
    points = []
    for key in range(lower, upper + 1):
        period_start, period_end = period_bounds(key, grain)
        totals = buckets[key]
        points.append({
            "period": period_start, "start": max(start, period_start), "end": min(end, period_end),
            **totals.serialize(), "units": totals.units if totals.records else None, "observed_days": coverage[key],
        })
    return {"points": points, "older": older, "pages": pages}


def rank(groups: dict[str | None, Totals], descending: bool = True) -> list[dict]:
    ordered = sorted(groups.items(), key=lambda item: (
        -item[1].units if descending else item[1].units, item[0] is None, item[0] or "",
    ))
    return [{"value": value, **total.serialize()} for value, total in ordered[:RANK_LIMIT]]


def distribution(values: list[float]) -> list[dict]:
    if not values:
        return []
    minimum, maximum = min(values), max(values)
    size = min(8, math.ceil(math.sqrt(len(values)))) if minimum != maximum else 1
    bounds = [minimum + (maximum - minimum) * i / size for i in range(size)] + [maximum]
    counts = [0] * size
    for value in values:
        counts[bisect_right(bounds[1:-1], value)] += 1
    return [{"lower": bounds[i], "upper": bounds[i + 1], "days": count} for i, count in enumerate(counts)]


def weekdays(days: dict[date, Totals]) -> list[dict]:
    subsets: tuple[list[float], list[float]] = ([], [])
    for day, totals in days.items():
        subsets[day.weekday() >= 5].append(totals.units)
    return [{"name": name, "days": len(values), "average": fmean(values) if values else None}
            for name, values in zip(("Weekdays", "Weekends"), subsets)]


def seasonal_profile(days: dict[date, Totals]) -> list[dict]:
    """Each represented year-month contributes one equally weighted observed-day mean."""
    year_months: dict[tuple[int, int], list[float]] = defaultdict(list)
    for day, totals in days.items():
        year_months[(day.year, day.month)].append(totals.units)
    months: dict[int, list[float]] = defaultdict(list)
    for (_, month), values in year_months.items():
        months[month].append(fmean(values))
    return [{"month": month, "average": fmean(months[month]) if months[month] else None,
             "year_months": len(months[month])} for month in range(1, 13)]


def outliers(days: dict[date, Totals], ordered_values: list[float]) -> dict:
    if len(ordered_values) < 8:
        return {"lower": None, "upper": None, "count": 0, "examples": []}
    q1, q3 = quantile(ordered_values, .25), quantile(ordered_values, .75)
    distance = 1.5 * (q3 - q1)
    lower, upper = q1 - distance, q3 + distance
    flagged = [(day, total.units) for day, total in days.items() if total.units < lower or total.units > upper]
    flagged.sort(key=lambda item: (-max(lower - item[1], item[1] - upper), item[0]))
    return {
        "lower": lower, "upper": upper, "count": len(flagged),
        "examples": [{"date": day, "units": units, "direction": "High" if units > upper else "Low"}
                     for day, units in flagged[:20]],
    }


def analytical_insights(total: Totals, missing_days: int, top: list[dict], pattern: list[dict],
                        season: list[dict], unusual: dict) -> list[dict]:
    if not total.records:
        return []
    insights = []
    if missing_days:
        insights.append({"title": "Gaps in coverage", "detail": (
            f"{missing_days:,} selected calendar days have no matching records. Missing days are excluded from daily averages."
        )})
    if total.units > 0 and len(top) > 1:
        leader = top[0]
        share = leader["units"] / total.units
        if top[1]["units"] == leader["units"]:
            insights.append({"title": "Products tied for highest volume", "detail": (
                f"Joint leaders each account for {share:.1%} of observed units in this selection."
            )})
        else:
            insights.append({"title": "Leading product", "detail": (
                f"{leader['value'][:160]} accounts for {share:.1%} of observed units in this selection."
            )})
    weekday, weekend = pattern
    if min(weekday["days"], weekend["days"]) >= 2:
        insights.append({"title": "Daily volume by day type", "detail": (
            f"Observed weekdays averaged {weekday['average']:,.2f} units and observed weekends averaged "
            f"{weekend['average']:,.2f} units across {weekday['days']:,} and {weekend['days']:,} days respectively."
        )})
    if not season or min(month["year_months"] for month in season) < 2:
        insights.append({"title": "Seasonality evidence is limited", "detail": (
            "At least two observed year-months for every calendar month are needed for a full year-over-year seasonal comparison."
        )})
    else:
        strongest = max(season, key=lambda item: item["average"])
        insights.append({"title": "Calendar-month comparison", "detail": (
            f"{calendar.month_name[strongest['month']]} is at the observed maximum of {strongest['average']:,.2f} "
            "average units per observed day. This is a descriptive comparison."
        )})
    if unusual["count"]:
        insights.append({"title": "Unusual daily totals", "detail": (
            f"{unusual['count']:,} observed days fall outside 1.5× IQR fences. Inspect their source records for context."
        )})
    return insights


def analyze(index: SalesIndex, filters: ReportRequest) -> dict:
    start, end = index.bounds(filters)
    whole = Totals()
    days: dict[date, Totals] = defaultdict(Totals)
    products: dict[str | None, Totals] = defaultdict(Totals)
    stores: dict[str | None, Totals] = defaultdict(Totals)
    categories: dict[str | None, Totals] = defaultdict(Totals)
    for row in index.matching(filters):
        whole.collect(row)
        days[row.day].collect(row)
        products[row.product].collect(row)
        stores[row.store].collect(row)
        categories[row.category].collect(row)
    values = sorted(total.units for total in days.values())
    average = fmean(values) if values else None
    deviation = pstdev(values) if len(values) >= 2 else None
    missing_days = max(0, (end - start).days + 1 - len(days))
    top = rank(products)
    pattern = weekdays(days)
    season = seasonal_profile(days)
    unusual = outliers(days, values)
    return {
        "start": start, "end": end, "summary": {
            **whole.serialize(), "observed_days": len(days), "missing_days": missing_days,
            "distinct_products": len(products), "mean": average, "deviation": deviation,
            "cv": deviation / average if deviation is not None and average else None,
        },
        "trend": sales_trend(days, start, end, filters.grain, filters.older),
        "top_products": top, "low_products": rank(products, False),
        "stores": rank(stores), "categories": rank(categories),
        "distribution": distribution(values), "day_types": pattern, "seasonality": season, "outliers": unusual,
        "insights": analytical_insights(whole, missing_days, top, pattern, season, unusual),
    }


def dimension_options(index: SalesIndex, request: OptionsRequest) -> dict:
    query = request.query.strip().casefold()
    values: set[str] = set()
    scope = request.model_copy(update={"product": None}) if request.dimension == "category" else request
    for row in index.matching(scope, request.dimension):
        value = getattr(row, request.dimension)
        if value is not None and query in value.casefold():
            values.add(value)
    ordered = sorted(values, key=lambda value: (value.casefold(), value))
    offset = request.offset
    return {"values": ordered[offset:offset + 30], "next_offset": offset + 30 if len(values) > offset + 30 else None}


def inspect_rows(index: SalesIndex, request: RowsRequest) -> dict:
    rows = []
    seen = 0
    for row in index.matching(request):
        if request.start_for_rows and row.day < request.start_for_rows:
            continue
        if request.end_for_rows and row.day > request.end_for_rows:
            continue
        if request.offset <= seen < request.offset + request.limit:
            rows.append(row.as_record())
        seen += 1
    return {"rows": rows, "total": seen}
