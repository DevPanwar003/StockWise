"""ABC–XYZ classification of observed product-store demand within one calendar window."""
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import groupby
from math import fsum, isclose, isfinite
from statistics import pstdev
from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

from .demand import Filters, SalesIndex

ZERO = Decimal(0)
GRADES_ABC = ("A", "B", "C")
GRADES_XYZ = ("X", "Y", "Z")


class Thresholds(BaseModel):
    abc_a: Decimal = Field(Decimal(".8"), gt=0, lt=1)
    abc_b: Decimal = Field(Decimal(".95"), gt=0, lt=1)
    xyz_x: float = Field(.5, ge=0, le=100)
    xyz_y: float = Field(1., gt=0, le=100)
    intermittent: float = Field(.4, gt=0, lt=1)
    min_days: int = Field(28, ge=2, le=365)
    min_coverage: float = Field(.7, gt=0, le=1)

    @model_validator(mode="after")
    def ordered(self):
        if self.abc_a >= self.abc_b or self.xyz_x >= self.xyz_y:
            raise ValueError("Each class cutoff must be lower than the next cutoff.")
        return self


Identifier = Annotated[str, Field(min_length=1, max_length=4096)]
Basis = Literal["revenue", "purchase_cost"]


class PurchaseCost(BaseModel):
    product: Identifier
    store: Identifier | None = None
    unit_cost: Decimal = Field(ge=0, le=100_000, decimal_places=2)


@dataclass
class Observations:
    daily: dict = field(default_factory=lambda: defaultdict(float))
    value_by_category: dict = field(default_factory=lambda: defaultdict(Decimal))
    categories: set = field(default_factory=set)
    unvalued: int = 0


def xyz(demand, window_days, thresholds):
    days = len(demand)
    zeros = sum(value == 0 for value in demand)
    zero_share = zeros / days
    coverage = days / window_days
    details = {"observed_days": days, "missing_days": window_days - days, "coverage": coverage,
               "zero_share": zero_share, "cv": None}
    if zeros == days:
        return {**details, "xyz": None, "xyz_reason": "zero_demand"}
    if days < thresholds.min_days or coverage < thresholds.min_coverage:
        return {**details, "xyz": None, "xyz_reason": "insufficient_history"}
    peak = max(demand)
    scaled = [value / peak for value in demand]
    cv = pstdev(scaled) / (fsum(scaled) / days)
    if zero_share >= thresholds.intermittent:
        return {**details, "xyz": "Z", "xyz_reason": "intermittent", "cv": cv}
    within_x = cv <= thresholds.xyz_x or isclose(cv, thresholds.xyz_x, rel_tol=1e-12)
    within_y = cv <= thresholds.xyz_y or isclose(cv, thresholds.xyz_y, rel_tol=1e-12)
    return {**details, "xyz": "X" if within_x else "Y" if within_y else "Z",
            "xyz_reason": "variability", "cv": cv}


def classify(index: SalesIndex, filters: Filters, basis: Basis, costs: dict, thresholds: Thresholds):
    start, end = index.bounds(filters)
    window_days = (end - start).days + 1
    groups = defaultdict(Observations)
    for sale in index.matching(filters):
        key = sale.product, sale.store
        item = groups[key]
        item.daily[sale.day] += sale.units
        item.categories.add(sale.category)
        if sale.units == 0:
            continue
        price = sale.price if basis == "revenue" else costs.get(key)
        if price is None or not isfinite(price) or price < 0:
            item.unvalued += 1
        else:
            item.value_by_category[sale.category] += Decimal(str(sale.units)) * Decimal(str(price))

    eligible = {key: sum(item.value_by_category.values(), ZERO) for key, item in groups.items() if not item.unvalued}
    total = sum(eligible.values(), ZERO)
    ranked = sorted(groups, key=lambda key: (-eligible.get(key, ZERO), key[0], key[1] is not None, key[1] or ""))
    prefix = ZERO
    rows = []
    categories = defaultdict(lambda: {"series": 0, "abc": Counter(), "xyz": Counter(), "value": ZERO})
    matrix = {(abc, grade): {"series": 0, "value": ZERO} for abc in GRADES_ABC for grade in GRADES_XYZ}
    for value, keys in groupby(ranked, key=lambda key: eligible.get(key, ZERO)):
        share_before = prefix / total if total else None
        abc = (None if share_before is None or value == 0 else
               "A" if prefix < thresholds.abc_a * total else "B" if prefix < thresholds.abc_b * total else "C")
        for key in keys:
            item = groups[key]
            stats = xyz(tuple(item.daily.values()), window_days, thresholds)
            prefix += value
            rows.append({"product": key[0], "store": key[1], "abc": abc, "value": float(value) if key in eligible else None,
                         "contribution": float(value / total) if total and key in eligible else None,
                         "cumulative_before": float(share_before) if abc else None,
                         "abc_reason": "ranked" if abc else "missing_value" if item.unvalued else "zero_value",
                         "unvalued_records": item.unvalued, "units": fsum(item.daily.values()),
                         "unit_cost": float(costs[key]) if basis == "purchase_cost" and key in costs else None, **stats})
            cell = matrix.get((abc, stats["xyz"]))
            if cell is not None:
                cell["series"] += 1
                cell["value"] += value
            for category in item.categories:
                summary = categories[category]
                summary["series"] += 1
                summary["abc"][abc or "unclassified"] += 1
                summary["xyz"][stats["xyz"] or "unclassified"] += 1
                if key in eligible:
                    summary["value"] += item.value_by_category[category]

    def serialize(summary):
        value = summary["value"]
        return {**summary, "value": float(value), "contribution": float(value / total) if total else None}

    return {"start": start, "end": end, "window_days": window_days, "basis": basis,
            "value_source": "Observed units × recorded selling price" if basis == "revenue" else
                            "Observed units × user-entered purchase unit cost, constant across the window",
            "total_value": float(total) if eligible else None,
            "missing_value_series": len(groups) - len(eligible),
            "insufficient_history_series": sum(row["xyz_reason"] == "insufficient_history" for row in rows),
            "zero_demand_series": sum(row["xyz_reason"] == "zero_demand" for row in rows),
            "unclassified_series": sum(not row["abc"] or not row["xyz"] for row in rows),
            "matrix": [{"abc": abc, "xyz": grade, **serialize(cell)} for (abc, grade), cell in matrix.items()],
            "categories": [{"category": key, **serialize(categories[key])}
                           for key in sorted(categories, key=lambda key: (key is None, key or ""))],
            "rows": rows}
