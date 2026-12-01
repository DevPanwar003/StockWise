from datetime import date, timedelta

import numpy as np
import pytest

from stockwise.backtesting import MAX_SELECTION_WINDOWS, backtest, mase_scale, origins, scores
from stockwise.demand import Sale, SalesIndex
from stockwise.features import build_index
from stockwise.forecasting import feature_matrix, split_dates
from tests.test_forecasting import KEY, sales
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_inventory_snapshots import activate_sales


def report(index, horizon=7):
    series = index.series[KEY]
    days = series.ordered
    y = np.asarray([series.days[day].units for day in days])
    return backtest(index, KEY, days, feature_matrix(index, KEY, days, None), y, split_dates(days),
                    horizon, 42, None, lambda *error: pytest.fail(str(error)))


def by_model(result, model):
    return next(row for row in result["models"] if row["model"] == model)


def test_fixed_origin_does_not_consume_target_actuals():
    result = report(sales(35, lambda i, _: 10. if i < 28 else 100.))
    naive = by_model(result, "naive")
    assert naive["test"]["mae"] == 90 and naive["test"]["bias"] == -90
    assert naive["validation"]["mae"] == 0
    assert naive["test"]["mase"] is None


def test_holdout_changes_never_change_selection_and_other_series_is_isolated():
    original = sales(100)
    changed = sales(100, lambda i, y: y if i < 80 else 1000 + i)
    other = Sale(150, date(2024, 3, 1), "A", 999000, "Other", "Food", 100, True)
    series = changed.series[KEY]
    rows = tuple(Sale(i + 2, date.fromordinal(day), "A", series.days[day].units, "N", "Food", 5., False)
                 for i, day in enumerate(series.ordered))
    with_other = build_index(SalesIndex(rows + (other,), tuple(row.day for row in rows + (other,)), 0))
    before, after, after_other = report(original), report(changed), report(with_other)
    assert before["recommended"] == after["recommended"]
    assert [row["validation"] for row in before["models"]] == [row["validation"] for row in after["models"]]
    assert by_model(before, "ridge")["test"] != by_model(after, "ridge")["test"]
    assert after == after_other == report(changed)


@pytest.mark.parametrize("horizon", [7, 14, 30])
def test_calendar_alignment_shared_dates_and_cap(horizon):
    result = report(sales(190, lambda i, _: float(12 if i % 8 == 0 else 0)), horizon)
    for phase, cap in (("validation", MAX_SELECTION_WINDOWS), ("test", 2)):
        previous = None
        windows = result["windows"][phase]
        assert 1 <= len(windows) <= cap
        for window in windows:
            origin, start, end = map(date.fromisoformat, (window["origin"], window["start"], window["end"]))
            assert origin + timedelta(days=1) == start and (end - start).days + 1 == horizon
            assert previous is None or previous < start
            previous = end
        for baseline in ("naive", "seasonal_naive"):
            assert by_model(result, baseline)[phase]["observations"] == len(windows) * horizon
    assert result["windows"]["validation"][-1]["end"] < result["windows"]["test"][0]["start"]


def test_missing_days_are_not_zero_filled_and_unsupported_window_unavailable():
    days = tuple(day for day in range(1, 101) if day != 96)
    assert origins(days, 80, 100, 7, 2) == (81, 88)
    assert origins(days, 92, 100, 7, 2) == ()
    assert mase_scale((1, 2, 4), [1, 3, 100]) == 2
    short = report(sales(35), 30)
    assert short["windows"] == {"validation": [], "test": []}
    assert short["recommended"] is None


def test_metrics_and_zero_denominators():
    observed = scores([([0, 4], [2, 3], 2), ([2], [2], 1)])
    assert observed == pytest.approx({"mae": 1, "rmse": (5/3)**.5, "wape": .5, "bias": 1/3,
                                      "observations": 3, "mase": .5})
    zero = by_model(report(sales(35, lambda *_: 0.)), "naive")["test"]
    assert zero == {"mae": 0, "rmse": 0, "wape": None, "bias": 0, "observations": 7, "mase": None}


def test_api_persists_backtest_without_changing_phase_one_evidence(client):
    sales_csv = "date,sku,store,units\n" + "".join(
        f"{date(2024, 1, 1) + timedelta(days=i)},A,N,{i%7+1}\n" for i in range(35))
    version = activate_sales(client, sales_csv)["version"]
    request = {"version": version, "product": "A", "store": "N", "backtest_horizon": 7}
    assert client.post("/api/models/runs", json={**request, "backtest_horizon": 10}).status_code == 422
    started = client.post("/api/models/runs", json=request)
    assert started.status_code == 202
    result = client.get("/api/models/runs/" + started.json()["id"]).json()["result"]
    assert result["recommended"] == result["backtest"]["recommended"] == "seasonal_naive"
    assert result["windows"]["test"]["observations"] == 7
    seasonal = next(row for row in result["models"] if row["model"] == "seasonal_naive")
    assert len(seasonal["test_points"]) == 7 and seasonal["artifact_version"]
