"""Bounded fixed-origin calibration and chronological monitoring."""
import math
from datetime import date
from statistics import fmean, stdev

import numpy as np

from .advanced_forecasting import ADVANCED_MODELS, advance
from .backtesting import MAX_HOLDOUT_WINDOWS, origins
from .forecast_studio import project
from .forecasting import BASELINE_FEATURES, Split, eligibility, fit
from .inventory_timeline import valid_units

MAX_CALIBRATION_WINDOWS = 40
LONG_HORIZON_HISTORY = 3600
REGIME_LOOKBACK = MAX_CALIBRATION_WINDOWS * 30 + 60 + 56
REGIME_CONFIRMATION_DAYS = 3
LEVELS = (80, 95)
MIN_WINDOWS = {80: 16, 95: 19}
SUPPORTED = ADVANCED_MODELS | BASELINE_FEATURES.keys()


def radius(errors, level):
    size = len(errors)
    rank = ((size + 1) * level + 99) // 100
    if size < MIN_WINDOWS[level] or rank > size:
        return None
    values = np.asarray(errors, dtype=float)
    if not np.isfinite(values).all() or np.ptp(values) <= max(1., float(np.max(np.abs(values)))) * 1e-12:
        return None
    left, right = values[:-1], values[1:]
    if not np.ptp(left) or not np.ptp(right):
        return None
    dependence = float(np.corrcoef(left, right)[0, 1])
    if not math.isfinite(dependence) or abs(dependence) > .45:
        return None
    return float(np.sort(np.abs(values))[rank - 1])


def replay_calibration(index, key, days, x, y, split, horizon, models, seed, holidays, log_failure,
                       *, regime_start=None):
    # Reserve the latest evaluation windows for reporting coverage on different observations.
    first = max(days[split.validation_end], regime_start + 1 if regime_start else 0)
    end = days[-1] - MAX_HOLDOUT_WINDOWS * horizon
    cutoffs = origins(days, first, end, horizon, MAX_CALIBRATION_WINDOWS)
    if len(cutoffs) < MIN_WINDOWS[80]:
        return {}
    positions = {day: i + 1 for i, day in enumerate(days)}
    output = {}
    for model in models:
        if model.key not in SUPPORTED:
            continue
        paths = []
        payload, fitted_end = None, 0
        try:
            for origin in cutoffs:
                stop = positions[origin]
                if eligibility(model, days[:stop], Split(stop, stop), x[:stop], y[:stop]):
                    continue
                if payload is None:
                    payload = fit(model, x[:stop], y[:stop], seed)
                elif model.key in ADVANCED_MODELS:
                    for actual in y[fitted_end:stop]:
                        advance(payload, actual)
                fitted_end = stop
                points = project(index, key, origin, horizon, payload, holidays, [], include_intervals=False)["points"]
                predicted = [point["forecast"] for point in points]
                observed = y[stop:stop + horizon]
                if len(observed) == horizon and all(valid_units(value) for value in (*observed, *predicted)):
                    paths.append((origin, [float(a) - b for a, b in zip(observed, predicted)]))
        except (ValueError, ArithmeticError, RuntimeError) as error:
            log_failure(model.key, "fixed-origin calibration", error)
            continue
        if len(paths) >= MIN_WINDOWS[80]:
            output[model.key] = {
                "horizon": horizon, "paths": paths, "regime_start": regime_start,
                "daily": {str(level): [radius(errors, level) for errors in zip(*(p[1] for p in paths))]
                          for level in LEVELS},
                "total": {str(level): radius([math.fsum(errors) for _, errors in paths], level) for level in LEVELS},
            }
    return output


def bound(value, width):
    if valid_units(value) and valid_units(width) and valid_units(value + width):
        return {"lower": max(0., value - width), "upper": value + width}
    return None


def calibration_warning(regime_start, evidence):
    if regime_start and (evidence or {}).get("regime_start") != regime_start:
        return "A demand or intermittency shift was detected. Comparable post-alert calibration evidence is unavailable."
    return None


def apply_daily_intervals(points, evidence, *, regime_start=None):
    matching = evidence if evidence and evidence.get("horizon") == len(points) else {}
    warning = calibration_warning(regime_start, matching)
    if warning:
        for point in points:
            point.update(intervals={}, lower=None, upper=None)
        return {"status": "unreliable", "origin_count": 0, "available_days": {"80": 0, "95": 0},
                "cumulative": {}, "reason": warning}
    daily = matching.get("daily", {})
    for point in points:
        value = point["forecast"]
        point["intervals"] = {}
        for level in LEVELS:
            widths = daily.get(str(level), [])
            if len(widths) == len(points) and (limits := bound(value, widths[point["lead"] - 1])):
                point["intervals"][str(level)] = limits
    counts = {str(level): sum(str(level) in point["intervals"] for point in points) for level in LEVELS}
    total = math.fsum(p["forecast"] for p in points) if all(valid_units(p["forecast"]) for p in points) else None
    totals = {level: limits for level, width in matching.get("total", {}).items() if (limits := bound(total, width))}
    return {"status": "calibrated" if any(counts.values()) else "insufficient_evidence",
            "origin_count": len(matching.get("paths", [])), "available_days": counts, "cumulative": totals,
            "reason": ("Pointwise empirical bands from non-overlapping, screened windows. Coverage is nominal."
                       if any(counts.values()) else
                       "This artifact and horizon lack sufficient non-overlapping, stable calibration evidence.")}


def recent_windows(days, values, cutoff, width):
    selected_days = tuple(days[-2 * width:])
    if selected_days != tuple(range(cutoff - 2 * width + 1, cutoff + 1)):
        return None
    selected = tuple(map(float, values[-2 * width:]))
    if len(selected) != 2 * width or not all(math.isfinite(value) for value in selected):
        return None
    return selected[:width], selected[width:]


def monitoring_signal(segments, rule, missing):
    if segments is None:
        return {"status": "insufficient_evidence", "value": None, "reason": missing}
    value, triggered, reason = rule(*segments)
    return {"status": "detected" if triggered else "clear", "value": value, "reason": reason}


def change(before, after, threshold, *, increase_only=False):
    base, current = fmean(before), fmean(after)
    delta = current - base
    se = math.sqrt(stdev(before)**2 / len(before) + stdev(after)**2 / len(after))
    shift = delta if increase_only else abs(delta)
    return delta, shift > 0 and shift >= max(threshold(base), 2 * se)


def demand_drift(days, values, cutoff):
    windows = recent_windows(days, values, cutoff, 28)

    def demand(before, after):
        value, hit = change(before, after, lambda base: .3 * base)
        return value, hit, "Recent vs prior 28-day mean demand. Alert threshold is 30% and two standard errors."

    def intermittency(before, after):
        value, hit = change([float(v == 0) for v in before], [float(v == 0) for v in after], lambda _: .20)
        return value, hit, "Change in observed zero share. Alert threshold is 20 percentage points and two standard errors."

    missing = "Requires 56 consecutive observed demand days through the cutoff."
    return {"demand": monitoring_signal(windows, demand, missing),
            "intermittency": monitoring_signal(windows, intermittency, missing)}


def error_drift(points, cutoff):
    valid = [p for p in points if valid_units(p.get("forecast")) and valid_units(p.get("actual"))]
    days = tuple(date.fromisoformat(p["date"]).toordinal() for p in valid)
    errors = [p["forecast"] - p["actual"] for p in valid]
    windows = recent_windows(days, errors, cutoff, 14)

    def deterioration(before, after):
        value, hit = change(list(map(abs, before)), list(map(abs, after)), lambda base: .35 * base, increase_only=True)
        return value, hit, "Recent one-day MAE increased by at least 35% and two standard errors when flagged."

    def bias(_, after):
        value = fmean(after)
        floor = max(.3 * fmean(abs(v) for v in after), 2 * stdev(after) / math.sqrt(len(after)))
        return value, abs(value) > 0 and abs(value) >= floor, "Signed one-day bias, forecast minus actual, across the latest 14 days."

    missing = "Requires 28 consecutive one-day holdout predictions through the cutoff."
    return {"error": monitoring_signal(windows, deterioration, missing),
            "bias": monitoring_signal(windows, bias, missing)}


def calibration_regime(days, values):
    """Latest alert confirmed by consecutive daily checks in the replay span."""
    start = max(55, len(days) - REGIME_LOOKBACK + 56)
    latest = None
    streaks = {"demand": 0, "intermittency": 0}
    for end in range(start, len(days)):
        signals = demand_drift(days[end - 55:end + 1], values[end - 55:end + 1], days[end])
        for name, signal in signals.items():
            streaks[name] = streaks[name] + 1 if signal["status"] == "detected" else 0
            if streaks[name] == REGIME_CONFIRMATION_DAYS:
                latest = days[end]
    return latest


def artifact_regime(result, series):
    if "calibration_regime_start" in result:
        return result["calibration_regime_start"]
    recent = series.ordered[-REGIME_LOOKBACK:]
    return calibration_regime(recent, tuple(series.days[day].units for day in recent))
