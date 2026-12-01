from datetime import date
from scripts import forecast_inventory_benchmark as bench

START = date(2020, 1, 1)
BASELINES = bench.MODELS[:2]


def frozen(model="naive"):
    return {h: {"selection": {"model": model, "status": "selected"}, "calibration": {},
                "candidate_windows": 0} for h in bench.HORIZONS}


def test_origins_refit_only_on_arrived_history_and_keep_selection_frozen(monkeypatch):
    project = bench.project
    seen = []

    def capture(index, key, cutoff, *args, **kwargs):
        assert max(index.series[key].days) == cutoff
        result = project(index, key, cutoff, *args, **kwargs)
        seen.append([point["forecast"] for point in result["points"]])
        return result

    monkeypatch.setattr(bench, "project", capture)
    boundary = 50
    history = (10.,) * boundary
    prep = frozen()
    before = bench.evaluate(bench.Case("before", START, history + (10.,) * 60), prep, boundary, BASELINES)
    changed = bench.evaluate(bench.Case("after", START, history + (100.,) * 60), prep, boundary, BASELINES)
    assert seen[:2] == seen[4:6]
    assert seen[2:4] != seen[6:]
    for horizon, results in before.items():
        assert results["rows"]["auto"]["metrics"]["observations"] == 2 * horizon
        assert results["rows"]["auto"]["metrics"]["mae"] == 0
        assert results["rows"]["auto"]["metrics"]["mase"] is None
        assert changed[horizon]["rows"]["auto"]["metrics"]["bias"] < 0
        assert changed[horizon]["selection"] == prep[horizon]["selection"]


def test_missing_observation_and_model_are_unavailable_without_cherry_picking():
    values = [0.] * 110
    values[50 + 9] = None
    results = bench.evaluate(bench.Case("gap", START, tuple(values)), frozen("missing"), 50, BASELINES)
    row = results[7]["rows"]["naive"]
    assert row["metrics"]["observations"] == 14
    assert row["metrics"]["wape"] is None
    assert row["inventory"]["fill_rate"] is None
    assert "unavailable" in results[7]["rows"]["auto"]
    assert "unavailable" in results[14]["rows"]["naive"]
    assert bench.compare([{"horizons": results}])["naive"]["unavailable"] == 3


def test_inventory_uses_receipt_timing_and_bounded_budget():
    actual = [10.] * 7
    result = bench.inventory(0, actual, actual)
    assert result == {"shortage": 30., "demand": 70., "ending_units": 2., "purchase_cents": 8400}
    budgeted = bench.inventory(0, [20.] * 30, [20.] * 30)
    assert budgeted["purchase_cents"] <= bench.BUDGET_CENTS
    assert budgeted["purchase_cents"] % (6 * bench.UNIT_CENTS) == 0
    assert budgeted["shortage"] >= 60


def test_intervals_expose_denominators_and_score_cumulative_separately():
    intervals = [{"intervals": {"80": {"lower": 0, "upper": 2}}}, {"intervals": {}}]
    result = bench.interval_summary([([1, 9], intervals, {"cumulative": {"80": {"lower": 5, "upper": 9}}})], "80")
    assert result["daily"] == {"coverage": 1, "width": 2, "available": 1, "attempted": 2}
    assert result["cumulative"] == {"coverage": 0, "width": 4, "available": 1, "attempted": 1}


def test_frozen_policy_uses_only_history_and_calibration_candidates(monkeypatch):
    history = (8., 9., 11.) * 100

    def selection(index, key, days, x, y, split, horizon, *rest, **kwargs):
        assert len(days) == len(history)
        assert tuple(y) == history
        return {"auto": {"model": "holt"}}

    def calibration(index, key, days, x, y, split, horizon, models, *rest):
        assert tuple(y) == history
        assert {model.key for model in models} == {"holt", "naive", "seasonal_naive"}
        return {"holt": {"horizon": horizon}}

    monkeypatch.setattr(bench, "backtest", selection)
    monkeypatch.setattr(bench, "replay_calibration", calibration)
    result = bench.prepare(START, history, [])
    assert result[14]["calibration"]["holt"] == {"horizon": 14}


def test_paired_synthetic_drift_is_new_and_measured_after_change():
    cases = {case.name: case for case in bench.synthetic_cases()}
    stable, shifted = cases["stable"], cases["drifting"]
    assert stable.values[:bench.HISTORY] == shifted.values[:bench.HISTORY]
    result = bench.monitoring(shifted.start, shifted.values, bench.HISTORY, True)["demand"]
    assert result["control_checks"] == 80
    assert result["false_alert_checks"] == 0
    assert 1 <= result["delay_days"] <= 28


def test_window_cap_prevents_95_percent_intervals_at_30_days():
    history = tuple(range(1, bench.MAX_TRAINING_HISTORY + 1))
    split = bench.split_dates(history)
    max_30 = bench.origins(history, history[split.validation_end],
                           history[-1] - bench.MAX_HOLDOUT_WINDOWS * 30, 30, 40)
    assert len(max_30) == 18 < bench.MIN_WINDOWS[95]
