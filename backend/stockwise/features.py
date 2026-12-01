"""Point-in-time feature generation for daily product–store series."""
import calendar
import json
import math
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from itertools import islice
from pathlib import Path
from statistics import fmean
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from .demand import SalesIndex
from .feature_registry import LAGS, MEAN_WINDOWS, REGISTRY, STD_WINDOWS

Key = tuple[str, str | None]
Value = str | float | int | bool | None
BUSINESS_FIELDS = ("price", "discount", "promotion", "category")
LATEST_WINDOW = 28
SLOPE_DENOMINATOR = sum((day - 13.5) ** 2 for day in range(28))


@dataclass(frozen=True, slots=True)
class HolidayCalendar:
    start: date
    end: date
    holidays: frozenset[date]

    @classmethod
    def load(cls, path: Path) -> "HolidayCalendar":
        with path.open(encoding="utf-8-sig") as source:
            data = json.load(source)
        start, end = date.fromisoformat(data["start"]), date.fromisoformat(data["end"])
        holidays = frozenset(date.fromisoformat(value) for value in data["holidays"])
        if start > end or any(not start <= holiday <= end for holiday in holidays):
            raise ValueError("Holiday calendar dates must be within its declared coverage.")
        return cls(start, end, holidays)

    def flag(self, day: date) -> bool | None:
        return day in self.holidays if self.start <= day <= self.end else None


@dataclass(slots=True)
class DailyObservation:
    units: float
    business: tuple[Value, ...]


@dataclass(slots=True)
class Series:
    days: dict[int, DailyObservation]
    ordered: tuple[int, ...]

    def latest_at(self, cutoff: int) -> int | None:
        position = bisect_right(self.ordered, cutoff)
        return self.ordered[position - 1] if position else None


@dataclass(frozen=True, eq=False, slots=True)
class FeatureIndex:
    series: dict[Key, Series]
    observed: tuple[tuple[int, Key], ...]
    earliest: date
    latest: date


def build_index(sales: SalesIndex) -> FeatureIndex:
    groups: dict[Key, dict[int, DailyObservation]] = {}
    observed = []
    for row in sales.rows:
        key = (row.product, row.store)
        day = row.day.toordinal()
        if key not in groups:
            groups[key] = {}
        series = groups[key]
        values = (row.price, row.discount, row.promotion, row.category)
        if day not in series:
            series[day] = DailyObservation(row.units, values)
            observed.append((day, key))
        else:
            point = series[day]
            point.units += row.units
            point.business = tuple(a if a == b else None for a, b in zip(point.business, values))
    observed.sort(key=lambda item: (item[0], item[1][0], item[1][1] is not None, item[1][1] or ""))
    return FeatureIndex({key: Series(days, tuple(days)) for key, days in groups.items()},
                        tuple(observed), sales.dates[0], sales.dates[-1])


class FeatureRequest(BaseModel):
    mode: Literal["history", "future"] = "history"
    start: date | None = None
    end: date | None = None
    product: str | None = Field(None, max_length=4096)
    store: str | None = Field(None, max_length=4096)
    as_of: date | None = None
    horizon: int = Field(7, ge=1, le=90)
    version: int | None = Field(None, ge=1)
    offset: int = Field(0, ge=0)
    limit: int = Field(25, ge=1, le=100)

    @model_validator(mode="after")
    def check_scope(self):
        if self.start and self.end and self.start > self.end:
            raise ValueError("Start date must be on or before the end date.")
        if self.mode == "future" and not (self.product and self.product.strip()):
            raise ValueError("Select or enter a product ID for a future preview.")
        return self


@dataclass(frozen=True, slots=True)
class Scope:
    mode: Literal["history", "future"]
    start: int
    end: int
    product: str | None = None
    store: str | None = None
    cutoff: int | None = None


def request_scope(index: FeatureIndex, request: FeatureRequest, store_mapped: bool) -> Scope:
    if request.mode == "future":
        if store_mapped and not (request.store and request.store.strip()):
            raise ValueError("Enter the exact Store ID for a future preview.")
        cutoff = (request.as_of or index.latest).toordinal()
        if cutoff + request.horizon > date.max.toordinal():
            raise ValueError("The horizon extends beyond the supported calendar.")
        return Scope("future", cutoff + 1, cutoff + request.horizon, request.product,
                     request.store if store_mapped else None, cutoff)
    return Scope("history", (request.start or index.earliest).toordinal(),
                 (request.end or index.latest).toordinal(), request.product, request.store)


def time_features(day: date, holidays: HolidayCalendar | None) -> dict[str, Value]:
    iso = day.isocalendar()
    weekly_angle = math.tau * day.weekday() / 7
    annual_angle = math.tau * (day.toordinal() - date(day.year, 1, 1).toordinal()) / (365 + calendar.isleap(day.year))
    return {
        "day": day.day, "day_of_week": iso.weekday, "week_of_year": iso.week, "iso_week_year": iso.year,
        "month": day.month, "quarter": (day.month - 1) // 3 + 1, "is_weekend": day.weekday() >= 5,
        "is_holiday": holidays.flag(day) if holidays else None,
        "weekly_sin": math.sin(weekly_angle), "weekly_cos": math.cos(weekly_angle),
        "annual_sin": math.sin(annual_angle), "annual_cos": math.cos(annual_angle),
    }


def demand_at(series: Series | None, day: int, cutoff: int, projected: dict[int, float] | None) -> float | None:
    if day > cutoff:
        return projected.get(day) if projected is not None else None
    point = series.days.get(day) if series is not None else None
    return point.units if point is not None else None


def demand_features(series: Series | None, target: int, cutoff: int,
                    projected: dict[int, float] | None = None) -> dict[str, Value]:
    previous = [demand_at(series, target - lag, cutoff, projected) for lag in range(1, LATEST_WINDOW + 1)]
    values: dict[str, Value] = {f"lag_{lag}": previous[lag - 1] for lag in LAGS}
    windows: dict[int, list[float]] = {}
    means: dict[int, float] = {}
    for size in MEAN_WINDOWS:
        observed = [value for value in previous[:size] if value is not None]
        if len(observed) == size:
            windows[size] = observed
            means[size] = fmean(observed)
        values[f"rolling_mean_{size}"] = means.get(size)
    for size in STD_WINDOWS:
        values[f"rolling_std_{size}"] = (
            math.sqrt(math.fsum((value - means[size]) ** 2 for value in windows[size]) / size)
            if size in windows else None
        )
    values["trend_slope_28"] = (math.fsum((i - 13.5) * value for i, value in enumerate(reversed(windows[28])))
                                / SLOPE_DENOMINATOR if 28 in windows else None)
    values["trend_change_7"] = fmean(windows[14][:7]) - fmean(windows[14][7:]) if 14 in windows else None
    return values


def generate(index: FeatureIndex, key: Key, ordinal: int, cutoff: int, future: bool,
             holidays: HolidayCalendar | None, projected: dict[int, float] | None = None) -> dict:
    # Always enforce strict past even if called with an invalid higher cutoff.
    cutoff = min(cutoff, ordinal - 1)
    series = index.series.get(key)
    latest = series.latest_at(cutoff) if series else None
    snapshot = series.days[latest] if latest is not None else None
    day = date.fromordinal(ordinal)
    business = snapshot.business if snapshot is not None else (None,) * len(BUSINESS_FIELDS)
    features = {
        **time_features(day, holidays), **demand_features(series, ordinal, cutoff, projected), "product": key[0], "store": key[1],
        **{f"{field}_as_of": value for field, value in zip(BUSINESS_FIELDS, business)},
    }
    return {
        "date": day, "as_of": date.fromordinal(cutoff) if cutoff >= 1 else None,
        "history_date": date.fromordinal(latest) if latest is not None else None,
        "observed_target": None if future or series is None else series.days[ordinal].units,
        "features": features,
    }


def selections(index: FeatureIndex, scope: Scope):
    if scope.mode == "future":
        assert scope.product is not None and scope.cutoff is not None
        key = (scope.product, scope.store)
        for ordinal in range(scope.start, scope.end + 1):
            yield ordinal, key, scope.cutoff
    else:
        for ordinal, key in index.observed:
            if ordinal > scope.end:
                break
            if ordinal < scope.start:
                continue
            if (scope.product is None or scope.product == key[0]) and (scope.store is None or scope.store == key[1]):
                yield ordinal, key, ordinal - 1


@lru_cache(maxsize=4)
def availability(index: FeatureIndex, scope: Scope, holidays: HolidayCalendar | None):
    counts = dict.fromkeys((feature.key for feature in REGISTRY), 0)
    total = 0
    for ordinal, key, cutoff in selections(index, scope):
        total += 1
        values = generate(index, key, ordinal, cutoff, scope.mode == "future", holidays)["features"]
        for name, value in values.items():
            if value is not None:
                counts[name] += 1
    return total, counts


def report(index: FeatureIndex, scope: Scope, request: FeatureRequest,
           mapped: dict, holidays: HolidayCalendar | None) -> dict:
    total, counts = availability(index, scope, holidays)
    rows = [generate(index, key, ordinal, cutoff, scope.mode == "future", holidays)
            for ordinal, key, cutoff in islice(selections(index, scope), request.offset, request.offset + request.limit)]

    def configured(source: str | None) -> bool:
        if source == "holiday_calendar":
            return holidays is not None
        return source is None or source in mapped

    return {
        "rows": rows, "total": total,
        "next_offset": request.offset + request.limit if request.offset + request.limit < total else None,
        "features": [{
            "key": feature.key, "label": feature.label, "group": feature.group, "description": feature.description,
            "configured": configured(feature.source), "available": counts[feature.key], "missing": total - counts[feature.key],
            "coverage": counts[feature.key] / total if total else None,
        } for feature in REGISTRY],
    }





