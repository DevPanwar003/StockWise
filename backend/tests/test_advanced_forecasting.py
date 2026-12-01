import json
import math
from datetime import date, timedelta

import numpy as np
import pytest

from stockwise.advanced_forecasting import ADVANCED_MODELS
from stockwise.forecast_studio import project
from stockwise.forecasting import FEATURES, MODELS, Split, eligibility, fit, predict
from tests.test_backtesting import by_model, report
from tests.test_forecasting import KEY, sales
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_inventory_snapshots import activate_sales


def model(key):
    return next(entry for entry in MODELS if entry.key == key)


def train(key, values):
    return fit(model(key), (), values, 42)


def predictions(payload, count, **kwargs):
    return predict(payload, np.empty((count, len(FEATURES))), **kwargs)


def test_holt_linear_and_declining_state():
    assert predictions(train("holt", list(range(1, 21))), 3) == pytest.approx([21, 22, 23])
    assert predictions(train("holt", list(range(20, 0, -1))), 3) == pytest.approx([0., 0., 0.])


def test_weekly_additive_trend_and_phase_after_json_roundtrip():
    actual = lambda i: 10 + i * .5 + (0, 4, -2, 1, 5, -3, 2)[i % 7]
    payload = json.loads(json.dumps(train("holt_winters", [actual(i) for i in range(31)]), allow_nan=False))
    assert predictions(payload, 16) == pytest.approx([actual(i) for i in range(31, 47)])
    assert predictions(payload, 3, lead=5) == pytest.approx([actual(i) for i in range(35, 38)])


def test_croston_sba_and_tsb_hand_calculation():
    values = [0, 4, 0, 0, 8] + [0] * 9
    size = 4 + .2 * (8 - 4)
    interval = 2 + .2 * (3 - 2)
    probability = (.5 * .9**2 + .1 * (1 - .5 * .9**2)) * .9**9
    assert predictions(train("croston", values), 4) == pytest.approx([size / interval] * 4)
    assert predictions(train("sba", values), 4) == pytest.approx([.9 * size / interval] * 4)
    assert predictions(train("tsb", values), 4) == pytest.approx([size * probability] * 4)
    more = train("tsb", values + [0] * 4)
    assert predictions(more, 1)[0] == pytest.approx(size * probability * .9**4)


@pytest.mark.parametrize("kind", sorted(ADVANCED_MODELS))
def test_zeros_short_history_and_future_evidence(kind):
    assert predictions(train(kind, [0.] * 35), 8) == [0.] * 8
    with pytest.raises(ValueError, match="Insufficient"):
        train(kind, [1.] * 5)
    with pytest.raises(ValueError, match="finite"):
        train(kind, [1.] * 34 + [math.nan])
    with pytest.raises(ValueError, match="nonnegative"):
        train(kind, [1.] * 34 + [-1])
    with pytest.raises(ValueError):
        train(kind, [1.] * 34 + [True])
    initial = sales(42)
    selected = initial.series[KEY]
    payload = train(kind, [selected.days[day].units for day in selected.ordered[:35]])
    cutoff = selected.ordered[34]
    future = sales(42, lambda i, y: y if i < 35 else y * 1000)
    first = project(initial, KEY, cutoff, 7, payload, None, [])
    other = project(future, KEY, cutoff, 7, payload, None, [])
    assert first == other and first["uncertainty"]["level"] is None
    assert [p["forecast"] for p in first["points"]] == predictions(payload, 7)
    prediction_before = predictions(payload, 1)[0]
    assert predictions(payload, 2, actual=[1000, 0])[0] == prediction_before
    assert predictions(payload, 1)[0] == prediction_before


def test_gaps_and_rolling_comparison():
    dates = tuple(day for day in range(1, 51) if day != 32)
    assert "consecutive" in eligibility(model("holt_winters"), dates, Split(35, 35), None, None)
    before = report(sales(160), 14)
    after = report(sales(160, lambda i, y: y if i < 128 else 500), 14)
    for key in ADVANCED_MODELS:
        selected = by_model(before, key)["validation"]
        assert selected == by_model(after, key)["validation"]
        assert selected["observations"] == by_model(before, "naive")["validation"]["observations"]
    assert before["recommended"] == after["recommended"]


def test_advanced_artifact_forecast_and_inventory_buffer(client):
    data = "date,sku,store,units,inventory\n" + "".join(
        f"{date(2025, 1, 1) + timedelta(days=i)},A,N,{i+1},30\n" for i in range(35))
    version = activate_sales(client, data)["version"]
    key = {"version": version, "product": "A", "store": "N"}
    run = client.post("/api/models/runs", json={**key, "backtest_horizon": 7})
    assert run.status_code == 202
    run_id = run.json()["id"]
    assert client.post(f"/api/models/runs/{run_id}/selection", json={"model": "holt"}).status_code == 200
    forecast = client.post("/api/forecasts", json={**key, "run_id": run_id, "model": "holt", "horizon": 7})
    assert forecast.status_code == 200, forecast.text
    assert [point["forecast"] for point in forecast.json()["points"]] == pytest.approx(range(36, 43))
    assert forecast.json()["uncertainty"]["level"] is None
    assert client.post("/api/forecasts/save", json={**key, "run_id": run_id, "model": "holt", "horizon": 7}).status_code == 200
    risk = client.post("/api/inventory-risk", json={"version": version, "lead_days": 7}).json()["rows"][0]
    assert risk["forecast_model"]["name"] == "Holt"
    assert risk["safety_stock"] is None
    response = client.post("/api/replenishment", json={"version": version, "lead_days": 7, "review_days": 7,
                                                       "service_level": .95})
    assert response.status_code == 200
    row = response.json()["rows"][0]
    assert row["suggested_units"] is None and row["protection_calibration"]["method"] == "unavailable"
