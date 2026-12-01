import random
from datetime import date, timedelta

import pytest

from stockwise.demand import Sale, SalesIndex
from stockwise.features import build_index
from stockwise.forecast_studio import interval_bounds, project, ses_interval
from stockwise.forecasting import FEATURES
from tests.test_ingestion import activate, client, settings, upload, validate  # noqa: F401

START = date(2025, 1, 1)
KEY = ("A", "N")
API = "/api/forecasts"


def source(last=7, future=0, gap=None):
    rows = tuple(
        Sale(i + 2, START + timedelta(days=i), KEY[0], float(i + 1 if i < last else 900),
             KEY[1], "Food", 6 if i < last else 100, False)
        for i in range(last + future) if i != gap
    )
    return build_index(SalesIndex(rows, tuple(row.day for row in rows), 0))


def test_seasonal_forecast_recurses_and_ignores_actuals_after_origin():
    cutoff = START.toordinal() + 6
    model = {"kind": "seasonal_naive", "feature": "lag_7"}
    before = project(source(), KEY, cutoff, 14, model, None, [])
    later = project(source(future=14), KEY, cutoff, 14, model, None, [])
    assert before == later
    assert [row["forecast"] for row in before["points"]] == list(range(1, 8)) * 2
    assert before["summary"] == {"total": 56., "average": 4., "change": 6., "trend": "Rising", "available_days": 14}
    assert before["points"][7]["lags"][1] == {"lag": 7, "value": 1., "source": "predicted"}
    assert all(point["price"] == 6 for point in before["points"])
    assert all(point["lower"] is None for point in before["points"])


def test_moving_average_and_ridge_feed_predictions_only_into_future_history():
    cutoff = START.toordinal() + 6
    moving = project(source(), KEY, cutoff, 7, {"kind": "moving_average", "feature": "rolling_mean_7"}, None, [])
    assert moving["points"][0]["forecast"] == 4.
    assert moving["points"][1]["forecast"] == pytest.approx(31 / 7)
    count = len(FEATURES)
    coefficients = [0.] * (count * 2)
    coefficients[FEATURES.index("lag_1")] = 2.
    ridge = {"kind": "ridge", "medians": [0.] * count, "coefficients": coefficients, "intercept": 0.,
             "center": [0.] * (count * 2), "scale": [1.] * (count * 2)}
    result = project(source(future=7), KEY, cutoff, 7, ridge, None, [])
    assert [row["forecast"] for row in result["points"][:3]] == [14., 28., 56.]
    assert result["points"][1]["lags"][0]["source"] == "predicted"


def test_missing_calendar_observations_leave_incomplete_forecast():
    cutoff = START.toordinal() + 6
    result = project(source(gap=1), KEY, cutoff, 14, {"kind": "seasonal_naive", "feature": "lag_7"}, None, [])
    assert [point["lead"] for point in result["points"] if point["forecast"] is None] == [2, 9]
    assert result["summary"]["total"] is None and result["summary"]["average"] is None
    assert result["summary"]["available_days"] == 12
    assert any("lack required inputs" in item for item in result["warnings"])


def test_exponential_smoothing_requires_supported_holdout_errors():
    generator = random.Random(11)
    model = {"kind": "ses", "alpha": .5, "state": 25.}
    holdout = [{"date": (START + timedelta(days=i)).isoformat(), "actual": 25 + generator.gauss(0, 1),
                "forecast": 25.} for i in range(500)]
    interval = ses_interval(model, holdout)
    assert interval["level"] == .95, interval["reason"]
    one = interval_bounds(25., 1, .5, interval)
    ten = interval_bounds(25., 10, .5, interval)
    assert ten[0] < one[0] < 25 < one[1] < ten[1]
    assert interval_bounds(0., 1, .5, interval)[0] == 0
    assert ses_interval(model, holdout[:20])["level"] is None
    assert ses_interval(model, [*holdout[:25], *holdout[26:]])["level"] is None
    biased = [{**row, "actual": row["actual"] + 10} for row in holdout]
    assert ses_interval(model, biased)["level"] is None
    assert ses_interval({"kind": "ridge"}, holdout)["level"] is None


def test_forecast_api_uses_saved_series_model_and_horizon(client, settings):
    assert client.get(API).json() == {"dataset": None}
    content = ("date,sku,units,store,category\n" +
               "".join(f"{START + timedelta(days=i)},A,{10 + i % 7},N,F\n" for i in range(35)) +
               "2025-01-01,B,3,N,D\n")
    draft = upload(client, content.encode())
    evaluated = validate(client, draft, draft["preview"]["suggested_mapping"])
    assert activate(client, evaluated).status_code == 200
    scope = {"version": 1, "product": "A", "store": "N", "category": "F"}
    cold = client.post(API + "/models", json={**scope, "product": "B", "category": "D"}).json()
    assert cold["observed_days"] == 1 and cold["models"] == []
    assert client.post(API + "/models", json=scope).json()["models"] == []
    assert client.post(API + "/models", json={**scope, "category": "D"}).status_code == 422
    run = client.post("/api/models/runs", json=scope).json()
    choices = client.post(API + "/models", json=scope).json()["models"]
    assert {item["model"] for item in choices} == {"naive", "moving_average", "seasonal_naive", "holt", "croston", "sba", "tsb"}
    query = {**scope, "run_id": run["id"], "model": "seasonal_naive", "horizon": 14, "history_days": 30}
    response = client.post(API, json=query)
    assert response.status_code == 200, response.text
    result = response.json()
    assert len(result["history"]) == 30 and len(result["points"]) == 14
    assert result["points"][0]["date"] == "2025-02-05" and result["points"][0]["forecast"] == 10
    assert result["summary"]["total"] == 182
    assert result["model"]["artifact_version"] and result["model"]["trained_at"]
    assert result["performance"]["validation"]["mae"] == 0
    naive = client.post(API, json={**query, "model": "naive", "horizon": 7}).json()
    assert naive["summary"]["total"] == 112
    assert client.post(API, json={**query, "product": "B", "category": "D"}).status_code == 404
    assert client.post(API, json={**query, "version": 2}).status_code == 409
    assert client.post(API, json={**query, "horizon": 21}).status_code == 422
    path = settings.storage / "models" / run["id"] / "seasonal_naive.json"
    path.write_text("{}", encoding="utf-8")
    assert client.post(API, json=query).status_code == 409


