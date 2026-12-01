"""Fixed-origin comparisons on bounded, disjoint chronological windows."""
import math
from bisect import bisect_right
from itertools import chain

from .automatic_selection import auto_select, profile_demand
from .forecast_studio import project
from .forecasting import BASELINE_FEATURES, MODELS, PERIOD, Split, day_string, eligibility, fit, metrics, recommend

MAX_SELECTION_WINDOWS = 5
MAX_HOLDOUT_WINDOWS = 2
HORIZONS = (7, 14, 30)


def origins(days, first, last, horizon, limit):
    """Use recent complete target windows with enough shared seasonal-baseline history."""
    observed = set(days)
    selected = []
    boundary = last
    for origin in reversed(days):
        if not first <= origin + 1 or origin + horizon > boundary:
            continue
        if any(day not in observed for day in range(origin - PERIOD + 1, origin + horizon + 1)):
            continue
        selected.append(origin)
        if len(selected) == limit:
            break
        boundary = origin
    return tuple(reversed(selected))


def mase_scale(days, actual):
    differences = [abs(actual[i] - actual[i - 1]) for i in range(1, len(days)) if days[i] - days[i - 1] == 1]
    return math.fsum(differences) / len(differences) if differences else 0.


def scores(windows):
    actual = list(chain.from_iterable(points[0] for points in windows))
    predicted = list(chain.from_iterable(points[1] for points in windows))
    result = metrics(actual, predicted)
    mase = None
    if all(scale > 0 for _, _, scale in windows):
        scaled = [abs(a - p) / scale for observations, forecasts, scale in windows for a, p in zip(observations, forecasts)]
        # Scale before summing to avoid overflow for very small denominators.
        if all(math.isfinite(value) for value in scaled):
            mase = math.fsum(value / len(actual) for value in scaled)
    return {**result, "mase": mase}


def backtest(index, key, days, x, y, split, horizon, seed, holidays, log_failure, *, reliable=None):
    if type(horizon) is not int or horizon not in HORIZONS:
        raise ValueError("Backtest horizon must be 7, 14, or 30 days.")
    # Independent evidence supports the stronger challenger gate at seven days.
    if reliable is None:
        reliable = horizon == 7
    partitions = {
        "validation": origins(days, days[split.train_end], days[split.validation_end - 1],
                              horizon, MAX_SELECTION_WINDOWS if reliable else 3),
        "test": origins(days, days[split.validation_end], days[-1], horizon, MAX_HOLDOUT_WINDOWS),
    }
    series = index.series[key]
    report = {"horizon": horizon, "windows": {}, "models": [], "recommended": None}
    inputs = {}
    for phase, cutoffs in partitions.items():
        report["windows"][phase] = [
            {"origin": day_string(origin), "start": day_string(origin + 1), "end": day_string(origin + horizon)}
            for origin in cutoffs
        ]
        inputs[phase] = []
        for origin in cutoffs:
            end = bisect_right(days, origin)
            actual = [series.days[day].units for day in range(origin + 1, origin + horizon + 1)]
            inputs[phase].append((origin, end, actual, mase_scale(days[:end], y[:end])))

    def evaluate_phase(model, phase):
        folds = inputs[phase]
        if not folds:
            return None, "No complete shared horizon with seasonal history fits this partition.", []
        stateless = fit(model, (), (), seed) if model.key in BASELINE_FEATURES else None
        outcomes = []
        try:
            for origin, end, actual, scale in folds:
                problem = eligibility(model, days[:end], Split(end, end), x[:end], y[:end])
                if problem:
                    return None, f"Origin {day_string(origin)}: {problem}", []
                payload = stateless if stateless is not None else fit(model, x[:end], y[:end], seed)
                points = project(index, key, origin, horizon, payload, holidays, [], include_intervals=False)["points"]
                forecast = [point["forecast"] for point in points]
                if any(value is None for value in forecast):
                    return None, f"Forecast is incomplete at origin {day_string(origin)}.", []
                outcomes.append((actual, forecast, scale))
            return scores(outcomes), None, [scores([outcome])["mae"] for outcome in outcomes] if phase == "validation" else []
        except Exception as error:
            log_failure(model.key, f"rolling backtest {phase}", error)
            return None, f"Evaluation failed ({type(error).__name__}).", []

    for model in MODELS:
        score, reason, folds = evaluate_phase(model, "validation")
        report["models"].append({"model": model.key, "name": model.name,
                                 "status": "trained" if score is not None else "ineligible",
                                 "validation": score, "validation_note": reason, "validation_fold_mae": folds})
    if all(any(row["model"] == baseline and row["validation"] is not None for row in report["models"])
           for baseline in ("naive", "seasonal_naive")):
        report["recommended"] = recommend(report["models"])
    training = split.train_end
    profile = profile_demand(days[:training], y[:training])
    events = sum(value > 0 for _, _, actual, _ in inputs["validation"] for value in actual)
    report["auto"] = auto_select(profile, report["models"], len(partitions["validation"]), events, reliable=reliable)
    for model, row in zip(MODELS, report["models"]):
        row["test"], row["test_note"], _ = evaluate_phase(model, "test")
    return report
