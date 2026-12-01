"""Fixed-origin recursive forecasts and model-specific uncertainty."""
import math
from datetime import date
from statistics import fmean, stdev

from scipy import stats

from .advanced_forecasting import ADVANCED_MODELS
from .feature_registry import LAGS
from .features import FeatureIndex, HolidayCalendar, Key, generate
from .forecasting import day_string, feature_row, load_booster, predict

MIN_CALIBRATION = 30


def ses_interval(payload: dict, holdout: list[dict]) -> dict:
    """Approximate ETS(A,N,N) intervals using one-step holdout innovations."""
    unavailable = {"level": None, "calibration_days": len(holdout), "scale": None}
    if payload["kind"] != "ses":
        return {**unavailable, "reason": "This artifact has no horizon-specific uncertainty model. One-day validation errors are not reused as multi-day intervals."}
    if len(holdout) < MIN_CALIBRATION or any(point["forecast"] is None for point in holdout):
        return {**unavailable, "reason": f"Exponential smoothing needs at least {MIN_CALIBRATION} complete holdout residuals for an interval."}
    days = [date.fromisoformat(point["date"]).toordinal() for point in holdout]
    if any(b - a != 1 for a, b in zip(days, days[1:])):
        return {**unavailable, "reason": "Exponential smoothing intervals require consecutive daily holdout residuals."}
    residuals = [point["actual"] - point["forecast"] for point in holdout]
    spread = stdev(residuals)
    if spread <= max(map(abs, residuals)) * 1e-12:
        return {**unavailable, "reason": "Observed residual variation is too small to estimate uncertainty reliably."}
    center = fmean(residuals)
    lag_left, lag_right = residuals[:-1], residuals[1:]
    lag = stats.pearsonr(lag_left, lag_right).statistic if min(lag_left) != max(lag_left) and min(lag_right) != max(lag_right) else math.nan
    skew = stats.skew(residuals, bias=False)
    halfway = len(residuals) // 2
    early, late = stdev(residuals[:halfway]), stdev(residuals[halfway:])
    if abs(center) > .25 * spread or not math.isfinite(lag) or abs(lag) > .3 or not math.isfinite(skew) or abs(skew) > 1:
        return {**unavailable, "reason": "Holdout errors failed the bias, serial correlation, or skewness screening for this interval."}
    if min(early, late) == 0 or max(early, late) > 2 * min(early, late):
        return {**unavailable, "reason": "Holdout error spread changed substantially between the two halves of the holdout."}
    return {"level": .95, "calibration_days": len(residuals), "scale": spread, "reason": None}


def interval_bounds(value: float | None, horizon: int, alpha: float, calibration: dict):
    if calibration["scale"] is None or value is None:
        return None, None
    width = 1.95996398454 * calibration["scale"] * math.sqrt(1 + (horizon - 1) * alpha**2)
    return max(0., value - width), value + width


def project(index: FeatureIndex, key: Key, cutoff: int, horizon: int, payload: dict,
            calendar: HolidayCalendar | None, holdout: list[dict], *, include_intervals=True) -> dict:
    if cutoff + horizon > date.max.toordinal():
        raise ValueError("The selected horizon extends beyond the supported calendar.")
    series = index.series[key]
    later = {}
    booster = load_booster(payload) if payload["kind"] == "xgboost" else None
    calibration = ses_interval(payload, holdout) if include_intervals else {"scale": None}
    points = []
    for lead in range(1, horizon + 1):
        day = cutoff + lead
        row = generate(index, key, day, cutoff, True, calendar, projected=later)
        features = row["features"]
        estimate = predict(payload, feature_row(features), booster=booster, lead=lead)[0]
        if estimate is not None:
            later[day] = estimate
        low, high = interval_bounds(estimate, lead, payload.get("alpha", 0.), calibration)
        lags = []
        for lag in LAGS:
            source = day - lag
            value = features[f"lag_{lag}"]
            lags.append({"lag": lag, "value": value,
                         "source": "unavailable" if value is None else "predicted" if source > cutoff else "observed"})
        points.append({"date": day_string(day), "lead": lead, "forecast": estimate, "lower": low, "upper": high,
                       "lags": lags, "business_date": row["history_date"],
                       "price": features["price_as_of"], "discount": features["discount_as_of"],
                       "promotion": features["promotion_as_of"]})
    all_predicted = len(later) == horizon
    total = math.fsum(later.values()) if all_predicted else None
    change = points[-1]["forecast"] - points[0]["forecast"] if all_predicted else None
    trend = None if change is None else "Flat" if math.isclose(change, 0., abs_tol=1e-9) else "Rising" if change > 0 else "Falling"
    observed = [series.days[day].units for day in range(cutoff - 27, cutoff + 1) if day in series.days]
    recent = len(observed)
    warnings = []
    if not all_predicted:
        warnings.append("Some dates lack required inputs. Full-horizon totals and trend are unavailable.")
    if recent < 28:
        warnings.append(f"Only {recent} of the last 28 calendar days have observed demand. Gaps may weaken this forecast.")
    if observed and later and max(later.values()) > max(observed):
        warnings.append("At least one prediction exceeds the highest observed demand in the last 28 calendar days.")
    if payload["kind"] in {"ridge", "forest", "xgboost", "moving_average", "naive", "seasonal_naive"}:
        warnings.append("Later steps can depend on earlier predictions. One-day holdout scores do not measure errors over this horizon.")
    elif payload["kind"] in ADVANCED_MODELS:
        warnings.append("This forecast projects the model state at the origin. Its one-day holdout does not establish multi-day accuracy.")
    else:
        warnings.append("The exponential-smoothing level stays fixed after the cutoff. Its one-day holdout does not establish multi-day accuracy.")
    return {
        "points": points, "summary": {"total": total, "average": total / horizon if total is not None else None,
                                      "change": change, "trend": trend, "available_days": len(later)},
        "uncertainty": {key: value for key, value in calibration.items() if key != "scale"}, "warnings": warnings,
    }



