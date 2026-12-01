"""Point-in-time one-day forecasting, evaluation, and portable model payloads."""
import importlib.util
import json
import math
from dataclasses import dataclass
from datetime import date
from importlib.metadata import version
from time import perf_counter

import numpy as np
from scipy.optimize import minimize_scalar
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import Ridge

from .advanced_forecasting import ADVANCED_MODELS, fit_state, predict_state
from .features import FeatureIndex, HolidayCalendar, Key, generate

MAX_TRAINING_HISTORY = 3000
MIN_HISTORY = 15
PERIOD = 7
PIPELINE_VERSION = "1"
FEATURES = (
    "weekly_sin", "weekly_cos", "annual_sin", "annual_cos", "is_holiday",
    "lag_1", "lag_7", "lag_14", "lag_28", "rolling_mean_7", "rolling_mean_14", "rolling_mean_28",
    "rolling_std_7", "rolling_std_28", "trend_slope_28", "trend_change_7",
    "price_as_of", "discount_as_of", "promotion_as_of",
)


@dataclass(frozen=True, slots=True)
class Model:
    key: str
    name: str
    min_train: int
    config: dict


MODELS = (
    Model("naive", "Naive", 1, {"lag": 1}),
    Model("seasonal_naive", "Seasonal naive", 7, {"lag": PERIOD}),
    Model("moving_average", "Moving average", 7, {"window": PERIOD}),
    Model("ses", "Simple exponential smoothing", 28, {"alpha_bounds": [0.01, 0.99]}),
    Model("holt", "Holt", 14, {"alpha": .2, "beta": .1}),
    Model("holt_winters", "Holt-Winters (weekly additive)", 28, {"alpha": .2, "beta": .1, "gamma": .2, "period": PERIOD}),
    Model("croston", "Croston", 14, {"alpha": .2}),
    Model("sba", "SBA", 14, {"alpha": .2}),
    Model("tsb", "TSB", 14, {"alpha": .2, "beta": .1}),
    Model("ridge", "Ridge regression", 30, {"alpha": 1.0}),
    Model("forest", "Random forest", 60, {"n_estimators": 64, "max_depth": 6, "min_samples_leaf": 3, "n_jobs": 1}),
    Model("xgboost", "XGBoost", 100, {"n_estimators": 80, "max_depth": 4, "learning_rate": .08,
                                     "n_jobs": 1, "objective": "reg:squarederror", "tree_method": "hist"}),
)
MODEL_KEYS = {model.key for model in MODELS}
BASELINE_FEATURES = {"naive": "lag_1", "seasonal_naive": "lag_7", "moving_average": "rolling_mean_7"}


@dataclass(frozen=True, slots=True)
class Split:
    train_end: int
    validation_end: int


def split_dates(days: tuple[int, ...]) -> Split:
    if len(days) < MIN_HISTORY:
        raise ValueError(f"At least {MIN_HISTORY} observed days are needed for three chronological windows.")
    if any(left >= right for left, right in zip(days, days[1:])):
        raise ValueError("Split dates must be strictly increasing.")
    holdout = len(days) // 5
    return Split(len(days) - holdout * 2, len(days) - holdout)


def metrics(actual, predicted) -> dict:
    if len(actual) != len(predicted) or not len(actual):
        raise ValueError("Metrics require matching nonempty actual and prediction vectors.")
    if any(not math.isfinite(value) or value < 0 for value in actual):
        raise ValueError("Actual demand must be finite and nonnegative.")
    if any(not math.isfinite(value) or value < 0 for value in predicted):
        raise ValueError("Forecasts must be finite and nonnegative.")
    errors = [estimate - observed for observed, estimate in zip(actual, predicted)]
    absolute = math.fsum(abs(error) for error in errors)
    denominator = abs(math.fsum(actual))
    ratio = absolute / denominator if denominator else None
    return {
        "mae": absolute / len(errors), "rmse": math.sqrt(math.fsum(error**2 for error in errors) / len(errors)),
        "wape": ratio if ratio is not None and math.isfinite(ratio) else None,
        "bias": math.fsum(errors) / len(errors), "observations": len(errors),
    }


def day_string(day: int) -> str:
    return date.fromordinal(day).isoformat()


def window(days: tuple[int, ...]) -> dict:
    return {"start": day_string(days[0]), "end": day_string(days[-1]), "observations": len(days)}


def feature_matrix(index: FeatureIndex, key: Key, dates: tuple[int, ...], holidays: HolidayCalendar | None) -> np.ndarray:
    output = []
    for day in dates:
        features = generate(index, key, day, day - 1, True, holidays)["features"]
        output.append([features[name] for name in FEATURES])
    return np.asarray(output, dtype=np.float64)


def prepare(x: np.ndarray, medians: list | None = None):
    missing = np.isnan(x)
    if medians is None:
        medians = [float(np.median(column[~mask])) if np.any(~mask) else 0.
                   for column, mask in zip(x.T, missing.T)]
    return np.concatenate((np.where(missing, medians, x), missing.astype(float)), axis=1), medians


def smooth(actual, alpha: float, state=None):
    forecasts = []
    for value in actual:
        if state is None:
            state = float(value)
            continue
        forecasts.append(state)
        state += alpha * (float(value) - state)
    return forecasts, state


def fit(model: Model, x, y, seed: int) -> dict:
    key = model.key
    if key in ADVANCED_MODELS:
        if len(y) < model.min_train:
            raise ValueError("Insufficient observations for the configured model.")
        return fit_state(key, model.config, y)
    if key in BASELINE_FEATURES:
        return {"kind": key, "feature": BASELINE_FEATURES[key]}
    if key == "ses":
        def loss(alpha):
            forecasts, _ = smooth(y, alpha)
            return float(np.mean(np.square(y[1:] - forecasts)))
        result = minimize_scalar(loss, bounds=tuple(model.config["alpha_bounds"]), method="bounded")
        if not result.success:
            raise RuntimeError("Exponential smoothing optimization did not converge.")
        alpha = float(result.x)
        _, state = smooth(y, alpha)
        return {"kind": key, "alpha": alpha, "state": state}
    transformed, medians = prepare(x)
    payload = {"kind": key, "medians": medians}
    if key == "ridge":
        center = transformed.mean(axis=0)
        scale = transformed.std(axis=0)
        scale[scale == 0] = 1
        estimator = Ridge(**model.config, solver="svd").fit((transformed - center) / scale, y)
        return {**payload, "center": center.tolist(), "scale": scale.tolist(),
                "coefficients": estimator.coef_.tolist(), "intercept": float(estimator.intercept_)}
    if key == "forest":
        estimator = RandomForestRegressor(**model.config, random_state=seed).fit(transformed, y)
        trees = []
        for item in estimator.estimators_:
            tree = item.tree_
            trees.append({"left": tree.children_left.tolist(), "right": tree.children_right.tolist(),
                          "feature": tree.feature.tolist(), "threshold": tree.threshold.tolist(),
                          "value": tree.value[:, 0, 0].tolist()})
        return {**payload, "trees": trees}
    if key == "xgboost":
        from xgboost import XGBRegressor
        estimator = XGBRegressor(**model.config, random_state=seed).fit(transformed, y)
        booster = json.loads(estimator.get_booster().save_raw(raw_format="json"))
        return {**payload, "booster": booster}
    raise ValueError("Unsupported model kind.")


def tree_values(tree, x):
    output = []
    for row in x:
        node = 0
        while tree["left"][node] != -1:
            feature, threshold = tree["feature"][node], tree["threshold"][node]
            node = tree["left"][node] if row[feature] <= threshold else tree["right"][node]
        output.append(tree["value"][node])
    return output


def feature_row(features: dict) -> np.ndarray:
    return np.asarray([[features[name] for name in FEATURES]], dtype=np.float64)


def load_booster(payload: dict):
    from xgboost import Booster
    booster = Booster(params={"nthread": 1})
    booster.load_model(bytearray(json.dumps(payload["booster"]).encode()))
    booster.set_param({"nthread": 1})
    return booster


def predict(payload: dict, x: np.ndarray, actual=None, *, booster=None, lead=1):
    """State models consume actuals only in one-day diagnostics, after issuing each prediction."""
    kind = payload["kind"]
    if kind in BASELINE_FEATURES:
        values = x[:, FEATURES.index(payload["feature"])]
    elif kind in ADVANCED_MODELS:
        values = predict_state(payload, len(x), actual, lead)
    elif kind == "ses":
        values = (smooth(actual, payload["alpha"], payload["state"])[0]
                  if actual is not None else [payload["state"]] * len(x))
    else:
        transformed, _ = prepare(x, payload["medians"])
        if kind == "ridge":
            values = (((transformed - payload["center"]) / payload["scale"]) @ payload["coefficients"]
                      + payload["intercept"])
        elif kind == "forest":
            transformed = transformed.astype(np.float32)
            values = np.mean([tree_values(tree, transformed) for tree in payload["trees"]], axis=0)
        elif kind == "xgboost":
            from xgboost import DMatrix
            model = booster if booster is not None else load_booster(payload)
            values = model.predict(DMatrix(transformed, nthread=1))
        else:
            raise ValueError("Unsupported model payload.")
    return [max(0., float(value)) if math.isfinite(value) else None for value in values]


def eligibility(model: Model, dates: tuple[int, ...], split: Split, x, y) -> str | None:
    if len(dates[:split.train_end]) < model.min_train:
        return f"Requires {model.min_train} training days; this split has {split.train_end}."
    if model.key == "xgboost" and importlib.util.find_spec("xgboost") is None:
        return "XGBoost is optional and is not installed."
    if model.key in {"forest", "xgboost", "ridge"} and np.all(y[:split.train_end] == y[0]):
        return "Training demand is constant; the regression model adds no useful demand signal."
    if model.key in ADVANCED_MODELS and any(b - a != 1 for a, b in zip(dates[:split.validation_end - 1], dates[1:split.validation_end])):
        return "This model requires consecutive daily observations through the validation window."
    if model.key == "ses" and any(b - a != 1 for a, b in zip(dates[:split.train_end - 1], dates[1:split.train_end])):
        return "Exponential smoothing requires consecutive daily training observations."
    if model.key in BASELINE_FEATURES:
        source = FEATURES.index(BASELINE_FEATURES[model.key])
        if np.isnan(x[split.train_end:split.validation_end, source]).any():
            return "Required calendar history is missing for at least one shared validation date."
    return None


def evaluate(payload, x, actual, days) -> tuple[dict | None, list[dict]]:
    estimates = predict(payload, x, actual)
    points = [{"date": day_string(day), "actual": float(observed), "forecast": estimate}
              for day, observed, estimate in zip(days, actual, estimates)]
    return (None if any(value is None for value in estimates) else metrics(actual, estimates)), points


def recommend(results: list[dict]) -> str | None:
    comparable = [row for row in results if row["status"] == "trained" and row["validation"] is not None]
    if len(comparable) < 2:
        return None
    ordered = sorted(comparable, key=lambda row: (row["validation"]["mae"], row["validation"]["rmse"], row["model"]))
    # An exact metric tie supplies no evidence for a unique winner.
    first, second = ordered[:2]
    if all(math.isclose(first["validation"][metric], second["validation"][metric], rel_tol=1e-12, abs_tol=1e-12)
           for metric in ("mae", "rmse")):
        return None
    return first["model"]


def train(index: FeatureIndex, key: Key, seed: int, holidays: HolidayCalendar | None, save, log_failure,
          *, backtest_horizon: int | None = None) -> dict:
    from .forecast_monitoring import LONG_HORIZON_HISTORY, calibration_regime, demand_drift, error_drift, replay_calibration

    series = index.series[key]
    history_limit = LONG_HORIZON_HISTORY if backtest_horizon == 30 else MAX_TRAINING_HISTORY
    days = series.ordered[-history_limit:]
    results = [dict(model=model.key, name=model.name, config=model.config, status="ineligible", reason=None,
                    validation=None, test=None, test_note=None, training_seconds=None,
                    validation_points=[], test_points=[], next_day=None, artifact_version=None) for model in MODELS]
    configuration = {"pipeline_version": PIPELINE_VERSION, "seed": seed, "history_limit": history_limit,
                     "features": FEATURES, "numpy": version("numpy"), "scikit_learn": version("scikit-learn"),
                     "scipy": version("scipy"), "xgboost": version("xgboost") if importlib.util.find_spec("xgboost") else None,
                     "holiday_calendar": {"start": holidays.start.isoformat(), "end": holidays.end.isoformat(),
                                          "holidays": sorted(day.isoformat() for day in holidays.holidays)} if holidays else None}
    outcome = {"configuration": configuration, "observations": len(days), "windows": None,
               "models": results, "recommended": None}
    try:
        split = split_dates(days)
    except ValueError as error:
        for row in results:
            row["reason"] = str(error)
        return outcome
    left, right = split.train_end, split.validation_end
    outcome["windows"] = {"train": window(days[:left]), "validation": window(days[left:right]), "test": window(days[right:])}
    x = feature_matrix(index, key, days, holidays)
    y = np.asarray([series.days[day].units for day in days], dtype=float)
    next_x = feature_matrix(index, key, (days[-1] + 1,), holidays) if days[-1] < date.max.toordinal() else None
    advanced_history_complete = all(b - a == 1 for a, b in zip(days, days[1:]))
    for model, row in zip(MODELS, results):
        problem = eligibility(model, days, split, x, y)
        if problem:
            row["reason"] = problem
            continue
        training_seconds = 0.
        def fit_prefix(end):
            nonlocal training_seconds
            started = perf_counter()
            try:
                return fit(model, x[:end], y[:end], seed)
            finally:
                training_seconds += perf_counter() - started

        try:
            trained = fit_prefix(left)
            row["validation"], row["validation_points"] = evaluate(trained, x[left:right], y[left:right], days[left:right])
            if row["validation"] is None:
                raise ValueError("The model did not make a forecast for every validation date.")
        except Exception as error:
            log_failure(model.key, "validation", error)
            row.update(status="failed", reason=f"Validation failed ({type(error).__name__}).")
        else:
            # Test availability can never change the validation leaderboard or recommendation.
            row["status"] = "trained"
            try:
                if model.key in ADVANCED_MODELS and not advanced_history_complete:
                    row["test_note"] = "Daily observations contain gaps through the test window."
                else:
                    refitted = fit_prefix(right)
                    row["test"], row["test_points"] = evaluate(refitted, x[right:], y[right:], days[right:])
                    if row["test"] is None:
                        row["test_note"] = "Required inputs were missing on one or more test dates."
            except Exception as error:
                log_failure(model.key, "test", error)
                row["test_note"] = f"Holdout test failed ({type(error).__name__})."
            try:
                if model.key in ADVANCED_MODELS and not advanced_history_complete:
                    row["reason"] = "Deployment fit is unavailable because daily observations contain gaps."
                    row["training_seconds"] = training_seconds
                    continue
                final = fit_prefix(len(days))
                if next_x is not None:
                    row["next_day"] = {"date": day_string(days[-1] + 1), "forecast": predict(final, next_x)[0]}
                row["artifact_version"] = save(model.key, final)
            except Exception as error:
                log_failure(model.key, "final fit", error)
                row["reason"] = f"Final fit or artifact save failed ({type(error).__name__})."
        row["training_seconds"] = training_seconds
    outcome["monitoring"] = demand_drift(days, y, days[-1])
    outcome["calibration_regime_start"] = calibration_regime(days, y)
    for row in results:
        row["monitoring"] = error_drift(row["test_points"], days[-1])
    outcome["recommended"] = recommend(results)
    if backtest_horizon is not None:
        from .backtesting import backtest

        report = backtest(index, key, days, x, y, split, backtest_horizon, seed, holidays, log_failure)
        candidates = [model for model, row in zip(MODELS, results) if row["artifact_version"]]
        evidence = replay_calibration(index, key, days, x, y, split, backtest_horizon, candidates,
                                      seed, holidays, log_failure, regime_start=outcome["calibration_regime_start"])
        for row in results:
            if row["model"] in evidence:
                row["interval_evidence"] = evidence[row["model"]]
        outcome.update(backtest=report, recommended=report["recommended"])
    return outcome





