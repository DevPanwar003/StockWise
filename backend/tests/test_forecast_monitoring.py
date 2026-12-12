from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import numpy as np
import pytest

from stockwise.forecast_monitoring import apply_daily_intervals, demand_drift, error_drift, radius, replay_calibration
from stockwise.forecasting import MODELS, feature_matrix, split_dates
from stockwise.supply import planning_calibration
from tests.isolation import PREFIX, migrate_test_database
from tests.test_forecasting import KEY, sales
from tests.test_ingestion import client  # noqa: F401
from tests.test_inventory_snapshots import activate_sales


def test_quantile_ranks_screened_evidence_and_cumulative_bounds():
    errors = np.random.default_rng(82).normal(0, 2, 30)
    assert radius(errors, 80) == sorted(abs(errors))[24]
    assert radius(errors, 95) == sorted(abs(errors))[29]
    assert radius(errors[:18], 95) is None
    assert radius(np.arange(30), 80) is None
    assert radius(np.zeros(30), 80) is None
    points = [{"lead": i, "forecast": 10} for i in (1, 2)]
    evidence = {"horizon": 2, "paths": [None] * 30,
                "daily": {"80": [2, 2], "95": [4, 4]}, "total": {"80": 1, "95": 3}}
    result = apply_daily_intervals(points, evidence)
    assert result["available_days"] == {"80": 2, "95": 2}
    assert points[0]["intervals"]["95"] == {"lower": 6, "upper": 14}
    assert result["cumulative"]["95"] == {"lower": 17, "upper": 23}


def replay(index):
    series = index.series[KEY]
    days = series.ordered
    y = np.asarray([series.days[day].units for day in days])
    return replay_calibration(index, KEY, days, feature_matrix(index, KEY, days, None), y, split_dates(days),
                              7, [m for m in MODELS if m.key in ("holt", "naive")], 42, None,
                              lambda *error: pytest.fail(str(error)))


def test_replay_excludes_final_evaluation_labels():
    original = sales(850)
    changed = sales(850, lambda i, v: v if i < 836 else v * 20)
    evidence = replay(original)
    assert evidence and set(evidence) == {"holt", "naive"}
    assert evidence == replay(changed)
    origins = [origin for origin, _ in evidence["holt"]["paths"]]
    assert all(b - a >= 7 for a, b in zip(origins, origins[1:]))
    assert origins[-1] + 7 <= original.series[KEY].ordered[-15]


def test_monitoring_thresholds_and_missing_windows():
    days = list(range(1, 57))
    previous = [10.] * 28
    signals = demand_drift(days, previous + [0.] * 28, 56)
    assert all(signal["status"] == "detected" for signal in signals.values())
    assert demand_drift(days, previous * 2, 56)["demand"]["status"] == "clear"
    assert demand_drift(days[1:], (previous * 2)[1:], 56)["demand"]["status"] == "insufficient_evidence"
    points = [{"date": date.fromordinal(day).isoformat(), "actual": 10, "forecast": 10 if day <= 42 else 14}
              for day in range(29, 57)]
    result = error_drift(points, 56)
    assert result["error"]["status"] == result["bias"]["status"] == "detected"
    assert result["bias"]["value"] == 4
    assert error_drift(points[:-1], 56)["bias"]["status"] == "insufficient_evidence"


def test_planning_calibration_uses_signed_path_totals_and_scope_dates():
    rng = np.random.default_rng(82)
    errors = rng.normal(5, 1, 30)
    paths = [(730000 + i * 7, [float(error), -1., 2.] + [0.] * 4) for i, error in enumerate(errors)]
    row = {"model": "holt", "artifact_version": "hash", "interval_evidence": {"horizon": 7, "paths": paths}}
    ctx = SimpleNamespace(dataset=SimpleNamespace(version=1, report_id="r", sha256="s"))
    run = SimpleNamespace(id="run", result={})
    result = planning_calibration(ctx, KEY, run, row, {"kind": "holt"}, 0, (3, 8), .95)
    assert result[3]["units"] == pytest.approx(max(errors) + 1)
    assert result[8]["units"] is None
    assert planning_calibration(ctx, KEY, run, row, {"kind": "holt"}, 1, (3,), .95)[3]["units"] is None


def test_baseline_planning_uses_separate_fixed_origin_calibration():
    rng = np.random.default_rng(82)
    errors = rng.normal(5, 1, 30)
    evidence = {"horizon": 30, "regime_start": 729999,
                "paths": [(730000 + i * 30, [float(error)] + [1.] * 29)
                          for i, error in enumerate(errors)]}
    row = {"model": "naive", "artifact_version": "hash", "interval_evidence": evidence}
    ctx = SimpleNamespace(dataset=SimpleNamespace(version=1, report_id="r", sha256="s"))
    run = SimpleNamespace(id="run", result={"calibration_regime_start": 729999})
    payload = {"kind": "naive", "feature": "lag_1"}
    plan = planning_calibration(ctx, KEY, run, row, payload, 0, (7, 14, 30, 31), .95)
    for days in (7, 14, 30):
        assert plan[days]["units"] == pytest.approx(max(errors) + days - 1)
    assert plan[31]["units"] is None
    assert planning_calibration(ctx, KEY, run, row, payload, 1, (7,), .95)[7]["units"] is None
    assert planning_calibration(ctx, KEY, run, row, {**payload, "feature": "lag_7"}, 0, (7,), .95)[7]["units"] is None
    run.result["calibration_regime_start"] += 1
    assert planning_calibration(ctx, KEY, run, row, payload, 0, (7,), .95)[7]["units"] is None


@pytest.fixture
def settings():
    with TemporaryDirectory(prefix=PREFIX) as root:
        yield migrate_test_database(Path(root))


def test_forecast_reads_persisted_intervals_and_monitoring(client):
    rng = np.random.default_rng(91)
    initial = date(2022, 1, 1)
    series = "date,sku,store,units\n" + "".join(
        f"{initial + timedelta(days=i)},A,N,{units}\n" for i, units in enumerate(rng.integers(10, 40, 850)))
    version = activate_sales(client, series)["version"]
    scope = {"version": version, "product": "A", "store": "N"}
    run = client.post("/api/models/runs", json={**scope, "backtest_horizon": 7})
    assert run.status_code == 202
    request = {**scope, "run_id": run.json()["id"], "model": "holt", "horizon": 7}
    response = client.post("/api/forecasts", json=request)
    assert response.status_code == 200, response.text
    forecast = response.json()
    assert forecast["prediction_intervals"]["origin_count"] >= 19
    assert forecast["prediction_intervals"]["available_days"]["80"] > 0
    assert forecast["monitoring"]["demand"]["status"] in ("clear", "detected")
    other = client.post("/api/forecasts", json={**request, "horizon": 14}).json()
    assert other["prediction_intervals"]["status"] == "insufficient_evidence"
