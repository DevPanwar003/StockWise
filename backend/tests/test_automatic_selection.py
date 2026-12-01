from datetime import date, timedelta

import pytest

from stockwise.automatic_selection import auto_select, profile_demand
from tests.test_backtesting import report
from tests.test_forecasting import sales
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_inventory_snapshots import activate_sales


def row(model, mae, folds=None):
    return {"model": model, "validation": {"mae": mae, "rmse": mae, "observations": 28},
            "validation_fold_mae": folds or [mae, mae]}


def test_profiles_observed_zeros_gaps_and_seasonal_evidence():
    profile = profile_demand((1, 2, 4, 5, 6), [0, 2, 0, 6, 0])
    assert profile["pattern"] == "intermittent"
    assert profile["zero_frequency"] == .6 and profile["missing_days"] == 1
    assert profile["adi"] == 2.5 and profile["cv2"] == .25
    assert profile_demand(range(49), [i % 7 + 5 for i in range(49)])["pattern"] == "seasonal"
    assert profile_demand(range(49), [10+i for i in range(49)])["pattern"] == "trending"
    assert profile_demand(range(49), [0] * 49)["adi"] is None


def test_selects_consistent_candidate_and_handles_ties_and_fallback():
    baselines = [row("naive", 5), row("seasonal_naive", 5)]
    regular = {"pattern": "regular"}
    assert auto_select(regular, [], 0, 0)["status"] == "insufficient_evidence"
    assert auto_select(regular, baselines, 1, 5)["status"] == "fallback"
    close = auto_select(regular, baselines + [row("ridge", 4.95)], 2, 8)
    assert (close["status"], close["model"]) == ("uncertain", "naive")
    models = baselines + [row("ridge", 3.99), row("holt", 4.)]
    chosen = auto_select(regular, models, 2, 8)
    assert chosen["model"] == "holt" and chosen["status"] == "uncertain"
    assert auto_select(regular, list(reversed(models)), 2, 8) == chosen
    assert auto_select(regular, baselines + [row("ridge", 3.)], 2, 8)["status"] == "selected"


def test_sparse_protection_and_fold_consistency():
    sparse = {"pattern": "intermittent"}
    baseline = [row("naive", 5), row("seasonal_naive", 5.5)]
    assert auto_select(sparse, baseline + [row("ridge", 1)], 2, 2)["model"] == "naive"
    assert auto_select(sparse, baseline + [row("ridge", 4.6)], 2, 5)["model"] == "naive"
    assert auto_select(sparse, baseline + [row("ridge", 4., [2., 6.])], 2, 5)["model"] == "naive"
    assert auto_select(sparse, baseline + [row("tsb", 3.), row("ridge", 2.98)], 2, 5)["model"] == "tsb"


def test_holdout_changes_do_not_change_profile_or_auto_choice():
    original = report(sales(150), 14)
    shifted = report(sales(150, lambda i, y: y if i < 120 else y + 1000), 14)
    assert original["auto"] == shifted["auto"]
    assert original["auto"]["profile"]["history_days"] == 90
    assert original["models"][0]["test"] != shifted["models"][0]["test"]


def test_horizon_exact_series_and_old_artifact_fallback(client):
    release = date(2025, 1, 1)
    csv = "date,sku,store,units\n" + "".join(
        f"{release + timedelta(days=i)},A,N,{i % 7 + 1}\n" for i in range(35)) + "2025-02-04,A,S,3\n"
    version = activate_sales(client, csv)["version"]
    north = {"version": version, "product": "A", "store": "N"}
    run = client.post("/api/models/runs", json={**north, "backtest_horizon": 7})
    assert run.status_code == 202
    picked = client.post("/api/forecasts/models", json=north).json()["auto"]
    assert picked["7"]["status"] == "fallback" and picked["7"]["windows"] == 1
    assert picked["7"]["choice"]["model"] == "seasonal_naive"
    assert picked["7"]["choice"]["run_id"] == run.json()["id"]
    assert picked["14"]["status"] == "fallback" and picked["14"]["windows"] == 0
    assert picked["14"]["choice"]["model"] == "naive"
    south = client.post("/api/forecasts/models", json={**north, "store": "S"}).json()["auto"]
    assert south["7"]["status"] == "insufficient_evidence" and south["7"]["choice"] is None
