"""Deterministic additive trend, seasonal and intermittent-demand states."""
import math
from numbers import Real

ADVANCED_MODELS = {"holt", "holt_winters", "croston", "sba", "tsb"}


def demand(value):
    if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value) or value < 0:
        raise ValueError("Demand must be a finite nonnegative number.")
    return float(value)


def advance(state, observation):
    value = demand(observation)
    kind = state["kind"]
    alpha = state["alpha"]
    if kind in ("holt", "holt_winters"):
        level, trend = state["level"], state["trend"]
        season = state.get("season")
        seasonal = season[0] if season else 0.
        updated = alpha * (value - seasonal) + (1 - alpha) * (level + trend)
        beta = state["beta"]
        state["level"] = updated
        state["trend"] = beta * (updated - level) + (1 - beta) * trend
        if season:
            gamma = state["gamma"]
            state["season"] = season[1:] + [gamma * (value - updated) + (1 - gamma) * seasonal]
        return

    elapsed = state["elapsed"] + 1
    if value > 0:
        size = state["size"]
        state["size"] = value if size is None else size + alpha * (value - size)
        if kind == "tsb":
            probability = state["probability"]
            state["probability"] = 1 / elapsed if size is None else probability + state["beta"] * (1 - probability)
        else:
            interval = state["interval"]
            state["interval"] = elapsed if size is None else interval + alpha * (elapsed - interval)
        elapsed = 0
    elif kind == "tsb":
        state["probability"] *= 1 - state["beta"]
    state["elapsed"] = elapsed


def fit_state(kind, config, actual):
    values = [demand(value) for value in actual]
    state = {"kind": kind, **config}
    start = 0
    if kind == "holt_winters":
        period = config["period"]
        if period != 7 or len(values) < 2 * period:
            raise ValueError("Additive Holt-Winters initialization requires two complete weekly cycles.")
        first = math.fsum(values[:period]) / period
        second = math.fsum(values[period:2 * period]) / period
        trend = (second - first) / period
        level = first + trend * (period - 1) / 2
        state.update(level=level, trend=trend, season=[
            value - (level + (i - period + 1) * trend) for i, value in enumerate(values[:period])
        ])
        start = period
    elif kind == "holt":
        if len(values) < 2:
            raise ValueError("Holt initialization requires two observations.")
        state.update(level=values[1], trend=values[1] - values[0])
        start = 2
    else:
        if not values or kind not in ADVANCED_MODELS:
            raise ValueError("An intermittent-demand model requires observed history.")
        state.update(size=None, elapsed=0)
        if kind == "tsb":
            state["probability"] = 0.
        else:
            state["interval"] = 1.
    for observation in values[start:]:
        advance(state, observation)
    return state


def prediction(state, lead=1):
    kind = state["kind"]
    if kind == "holt":
        return state["level"] + lead * state["trend"]
    if kind == "holt_winters":
        season = state["season"]
        return state["level"] + lead * state["trend"] + season[(lead - 1) % len(season)]
    size = state["size"] or 0.
    if kind == "tsb":
        return size * state["probability"]
    correction = 1 - state["alpha"] / 2 if kind == "sba" else 1.
    return correction * size / state["interval"]


def predict_state(payload, count, actual, lead):
    if actual is None:
        return [prediction(payload, day) for day in range(lead, lead + count)]
    state = payload.copy()
    results = []
    for observation in actual:
        results.append(prediction(state))
        advance(state, observation)
    return results
