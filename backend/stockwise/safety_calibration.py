"""Exact-horizon safety stock from fixed-origin holdout forecast errors."""
import math
from datetime import date
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from statistics import fmean
from typing import TypedDict

import numpy as np

from .feature_api import feature_index
from .features import FeatureIndex, Key, Series, demand_at
from .forecasting import BASELINE_FEATURES
from .inventory_timeline import MAX_EVIDENCE_UNITS, valid_units
from .replenishment_export import digest

MIN_BLOCKS = 20
MAX_HOLDOUT_DAYS = 600
MAX_HORIZON = 60
SOURCE = "fixed_origin_model_holdout"
ErrorBlock = tuple[int, float]


class Calibration(TypedDict):
    method: str
    horizon: int
    service_target: float | None
    units: float | None
    candidate_windows: int
    usable_blocks: int
    source: str | None
    evidence_digest: str | None
    reason: str


def result(horizon: int, service: float, reason: str, *, method="unavailable",
           units=None, candidates=0, blocks=0, source=None, evidence_digest=None) -> Calibration:
    return {"method": method, "horizon": horizon,
            "service_target": service if valid_units(service) and .5 <= service <= .999 else None,
            "units": units, "candidate_windows": candidates, "usable_blocks": blocks,
            "source": source, "evidence_digest": evidence_digest, "reason": reason}


def baseline_path(series: Series, origin: int, horizon: int, feature: str) -> tuple[float, ...] | None:
    """Replay only the demand feature used by the verified stateless baseline."""
    predictions: dict[int, float] = {}
    for day in range(origin + 1, origin + horizon + 1):
        if feature == "rolling_mean_7":
            values = [demand_at(series, day - lag, origin, predictions) for lag in range(1, 8)]
            if not all(valid_units(value) for value in values):
                return None
            value = fmean(values)
        else:
            lag = 1 if feature == "lag_1" else 7
            value = demand_at(series, day - lag, origin, predictions)
        if not valid_units(value):
            return None
        predictions[day] = value
    return tuple(predictions.values())


def baseline_total(series: Series, origin: int, horizon: int, feature: str) -> float | None:
    predictions = baseline_path(series, origin, horizon, feature)
    return math.fsum(predictions) if predictions is not None else None


def rolling_errors(index: FeatureIndex, key: Key, start: int, end: int, horizon: int,
                   payload: dict) -> tuple[int, tuple[ErrorBlock, ...]]:
    if (key not in index.series or type(horizon) is not int or not 1 <= horizon <= MAX_HORIZON
            or type(start) is not int or type(end) is not int
            or not 2 <= start <= end <= date.max.toordinal()):
        return 0, ()
    kind, feature = payload.get("kind"), payload.get("feature")
    if not isinstance(kind, str) or kind not in BASELINE_FEATURES or feature != BASELINE_FEATURES[kind]:
        return 0, ()
    series = index.series[key]
    start = max(start, end - MAX_HOLDOUT_DAYS + 1)
    if end - start + 1 < horizon:
        return 0, ()
    # Work backwards to favor recent evidence. Candidate count measures complete actual windows
    # before forecast checks. Only successfully forecast, disjoint windows enter the sample.
    candidates = 0
    blocks = []
    next_end = end
    for finish in range(end, start + horizon - 2, -1):
        origin = finish - horizon
        if origin not in series.days:
            continue
        actuals = [series.days[day].units if day in series.days else None
                   for day in range(origin + 1, finish + 1)]
        if not all(valid_units(value) for value in actuals):
            continue
        actual = math.fsum(actuals)
        if not valid_units(actual):
            continue
        candidates += 1
        if finish > next_end:
            continue
        predicted = baseline_total(series, origin, horizon, feature)
        if valid_units(predicted):
            blocks.append((origin, actual - predicted))
            next_end = origin
    return candidates, tuple(reversed(blocks))


@lru_cache(maxsize=512)
def cached_errors(path: Path, report_hash: str, key: Key, artifact_version: str,
                  start: int, end: int, horizon: int, kind: str, feature: str):
    """Cache replay by immutable normalized revision, exact series, verified artifact and window."""
    return rolling_errors(feature_index(path), key, start, end, horizon, {"kind": kind, "feature": feature})


def calibrate(horizon: int, service: float, candidates: int, blocks: tuple[ErrorBlock, ...],
              provenance: tuple = ()) -> Calibration:
    if (type(horizon) is not int or not 1 <= horizon <= MAX_HORIZON
            or not valid_units(service) or not .5 <= service <= .999):
        return result(horizon if type(horizon) is int and 1 <= horizon <= MAX_HORIZON else 0,
                      service, "The calibration horizon or nominal target is invalid.")
    if (type(candidates) is not int or not len(blocks) <= candidates <= MAX_HOLDOUT_DAYS
            or any(type(origin) is not int or not 1 <= origin <= date.max.toordinal() - horizon
                   or type(error) not in (int, float) or not -MAX_EVIDENCE_UNITS <= error <= MAX_EVIDENCE_UNITS
                   for origin, error in blocks)
            or any(current - previous < horizon for (previous, _), (current, _) in zip(blocks, blocks[1:]))):
        return result(horizon, service, "Calibration evidence contains invalid or overlapping windows.")
    n = len(blocks)
    context = dict(candidates=candidates, blocks=n, source=SOURCE,
                   evidence_digest=digest([provenance, horizon, candidates, blocks]))
    rank = math.ceil((n + 1) * Decimal(str(service)))
    if n < MIN_BLOCKS or rank > n:
        required = max(MIN_BLOCKS, math.ceil(1 / (1 - Decimal(str(service)))) - 1)
        return result(horizon, service,
                      f"Automatic safety stock needs {required} usable non-overlapping holdout windows for this horizon and target.",
                      **context)
    errors = np.array([error for _, error in blocks], dtype=float)
    if np.ptp(errors) <= 1e-12 * np.max(np.abs(errors)):
        return result(horizon, service, "Observed cumulative errors have too little variation to estimate future uncertainty.",
                      **context)
    for lag in range(1, 4):
        left, right = errors[:-lag], errors[lag:]
        lag_correlation = (float(np.corrcoef(left, right)[0, 1])
                           if np.ptp(left) > 0 and np.ptp(right) > 0 else math.nan)
        if not math.isfinite(lag_correlation) or abs(lag_correlation) > .4:
            return result(horizon, service, "Non-overlapping holdout errors show dependence or too little variation to assess it.",
                          **context)
    units = max(0., float(np.sort(errors)[rank - 1]))
    return result(horizon, service,
                  "Empirical allowance for total demand over this horizon. Future coverage, earlier stockouts, and fill rate can differ.",
                  method="empirical", units=units, **context)
