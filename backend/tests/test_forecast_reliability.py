from datetime import date, timedelta
from types import SimpleNamespace

import numpy as np

from scripts import forecast_inventory_benchmark as bench
from stockwise.automatic_selection import auto_select
from stockwise.forecast_monitoring import (
    LONG_HORIZON_HISTORY, apply_daily_intervals, calibration_regime, replay_calibration,
)
from stockwise.forecasting import MODELS, split_dates
from stockwise.supply import planning_calibration
from tests.test_forecast_monitoring import settings  # noqa: F401
from tests.test_ingestion import client  # noqa: F401
from tests.test_inventory_snapshots import activate_sales


def score(model, folds):
    mean = sum(folds) / len(folds)
    return {"model": model, "validation": {"mae": mean, "rmse": mean}, "validation_fold_mae": folds}


def test_recent_losses_against_seasonal_baseline_block_a_challenger():
    rows = [score("naive", [12] * 5), score("seasonal_naive", [10] * 5),
            score("ridge", [1, 1, 1, 18, 18])]
    args = ({"pattern": "regular"}, rows, 5, 30)
    assert auto_select(*args)["model"] == "ridge"
    assert auto_select(*args, reliable=True)["model"] == "seasonal_naive"
    rows[-1] = score("ridge", [6] * 5)
    assert auto_select(*args, reliable=True)["model"] == "ridge"


def test_two_horizon_windows_are_enough_for_baselines_only():
    rows = [score("naive", [8, 8]), score("seasonal_naive", [7, 7]), score("ridge", [1, 1])]
    result = auto_select({"pattern": "regular"}, rows, 2, 14, reliable=True)
    assert (result["model"], result["status"]) == ("seasonal_naive", "fallback")


def replay(values, horizon, regime=None):
    index, days, x, actual = bench.inputs(date(2005, 1, 1), values, history_limit=LONG_HORIZON_HISTORY)

    def failed(_, __, error):
        raise error

    return replay_calibration(index, bench.KEY, days, x, actual, split_dates(days), horizon,
                              MODELS[:1], 2, None, failed, regime_start=regime).get("naive")


def test_long_horizon_replay_yields_95_without_reusing_reserved_dates():
    values = tuple(np.random.default_rng(825016).integers(15, 50, LONG_HORIZON_HISTORY).tolist())
    evidence = replay(values, 30)
    assert len(evidence["paths"]) == 22
    assert any(value is not None for value in evidence["daily"]["95"])
    offset = evidence["paths"][-1][0] - evidence["paths"][0][0]
    assert offset == 21 * 30
    changed = values[:-60] + (900,) * 60
    assert replay(changed, 30) == evidence


def test_regime_detection_then_recalibration_requires_completed_post_alert_windows():
    rng = np.random.default_rng(825017)
    values = tuple((30 + rng.integers(-7, 8, 1400) + 24 * (np.arange(1400) >= 1100)).tolist())
    first = date(2005, 1, 1).toordinal()
    days = tuple(range(first, first + len(values)))
    regime = calibration_regime(days[:1130], values[:1130])
    assert first + 1100 <= regime < first + 1130
    assert replay(values[:1130], 7, regime) is None
    points = [{"forecast": 30, "lead": i, "lower": 25, "upper": 35} for i in range(1, 8)]
    result = apply_daily_intervals(points, replay(values[:1100], 7), regime_start=regime)
    assert result["status"] == "unreliable" and all(p["lower"] is None for p in points)
    evidence = replay(values, 7, regime)
    assert evidence["regime_start"] == regime
    assert min(origin for origin, _ in evidence["paths"]) >= regime
    assert apply_daily_intervals(points, evidence, regime_start=regime)["status"] == "calibrated"


def test_planning_cannot_reuse_pre_alert_calibration():
    run = SimpleNamespace(result={"calibration_regime_start": 123})
    out = planning_calibration(None, bench.KEY, run, {"model": "holt"}, {"kind": "holt"}, 0, (7,), .95)
    assert out[7]["units"] is None and "post-alert" in out[7]["reason"]


def test_transient_alert_does_not_invalidate_calibration(monkeypatch):
    def signals(_, __, day):
        return {"demand": {"status": "detected" if day in (60, 61, 63, 64, 65) else "clear"},
                "intermittency": {"status": "clear"}}

    monkeypatch.setattr("stockwise.forecast_monitoring.demand_drift", signals)
    assert calibration_regime(tuple(range(1, 64)), [20.] * 63) is None
    assert calibration_regime(tuple(range(1, 66)), [20.] * 65) == 65


def test_longer_horizons_keep_existing_selectors(monkeypatch):
    from stockwise import backtesting
    from tests.test_backtesting import report
    from tests.test_forecasting import sales

    policies = []

    def select(*args, reliable):
        policies.append(reliable)
        return auto_select(*args, reliable=reliable)

    monkeypatch.setattr(backtesting, "auto_select", select)
    history = sales(35)
    report(history, 7)
    report(history, 14)
    report(history, 30)
    assert policies == [True, False, False]


def test_forecast_api_surfaces_suppressed_bands_after_a_shift(client):
    rng = np.random.default_rng(95348)
    start = date(2022, 1, 1)
    series = "date,sku,store,units\n" + "".join(
        f"{start + timedelta(days=i)},A,N,{value}\n"
        for i, value in enumerate(30 + rng.integers(-5, 6, 220) + 30 * (np.arange(220) >= 198))
    )
    version = activate_sales(client, series)["version"]
    scope = {"version": version, "product": "A", "store": "N"}
    run = client.post("/api/models/runs", json={**scope, "backtest_horizon": 7})
    assert run.status_code == 202
    response = client.post("/api/forecasts", json={**scope, "run_id": run.json()["id"], "model": "ses", "horizon": 7})
    assert response.status_code == 200, response.text
    forecast = response.json()
    assert forecast["prediction_intervals"]["status"] == "unreliable"
    assert forecast["uncertainty"]["level"] is None
    assert all(point["forecast"] is not None and point["upper"] is None for point in forecast["points"])
