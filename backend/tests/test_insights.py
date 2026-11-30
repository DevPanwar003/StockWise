import importlib.util
from datetime import date, timedelta

import numpy as np
import pytest

from stockwise.business_insights import business_report
from stockwise.demand import Filters, Sale, SalesIndex
from stockwise.explainability import explain
from stockwise.forecasting import FEATURES, MODELS, fit, predict
from tests.test_ingestion import activate, client, settings, upload, validate  # noqa: F401

START = date(2025, 1, 1)
API = "/api/insights"


def matrix(*units):
    values = np.zeros((len(units), len(FEATURES)))
    values[:, FEATURES.index("lag_1")] = units
    return values


def test_ridge_attribution_reconciles_reference_and_nonnegative_floor():
    n = len(FEATURES) * 2
    index = FEATURES.index("lag_1")
    center, coefficients = [0.] * n, [0.] * n
    center[index] = 10.
    coefficients[index] = 1.
    payload = {"kind": "ridge", "medians": [0.] * len(FEATURES), "center": center,
               "scale": [1.] * n, "coefficients": coefficients, "intercept": 1.}
    result = explain(payload, matrix(0), matrix(2, 18))
    assert result["method"] == "Linear contribution"
    assert result["prediction"] == 0 and result["raw"] == -9 and result["adjustment"] == 9
    assert result["local"][0]["key"] == "lag_1" and result["local"][0]["contribution"] == -10
    assert result["global"] == [{"key": "lag_1", "label": "Lag 1", "importance": 8.}]
    assert result["base"] + sum(row["contribution"] for row in result["local"]) + result["adjustment"] == result["prediction"]


def test_saved_forest_split_paths_and_baseline_support():
    feature = FEATURES.index("lag_1")
    tree = {"feature": [feature, -2, -2], "left": [1, -1, -1], "right": [2, -1, -1],
            "threshold": [5., -2., -2.], "value": [7., 4., 10.]}
    payload = {"kind": "forest", "medians": [0.] * len(FEATURES), "trees": [tree]}
    result = explain(payload, matrix(10), matrix(1, 10))
    assert result["prediction"] == 10 and result["base"] == 7
    assert result["local"][0]["contribution"] == 3 and result["global"][0]["importance"] == 3
    simple = explain({"kind": "naive", "feature": "lag_1"}, matrix(10), matrix(1))
    assert simple["prediction"] == 10 and simple["global"] == []
    state = explain({"kind": "ses", "state": 12., "alpha": .4}, matrix(1), matrix(2))
    assert state["prediction"] == 12 and state["local"] == [] and state["global"] == []
    assert explain({"kind": "naive", "feature": "lag_1"}, matrix(np.nan), matrix(1))["prediction"] is None


@pytest.mark.skipif(importlib.util.find_spec("xgboost") is None, reason="optional XGBoost dependency")
def test_native_tree_shap_matches_saved_booster_prediction():
    model = next(item for item in MODELS if item.key == "xgboost")
    domain = np.linspace(0, 14, 110)
    payload = fit(model, matrix(*domain), domain * 2, 42)
    target = matrix(10)
    result = explain(payload, target, matrix(2, 5, 10, 13))
    assert result["method"] == "TreeSHAP"
    assert result["prediction"] == pytest.approx(predict(payload, target)[0])
    assert result["raw"] == pytest.approx(result["base"] + sum(row["contribution"] for row in result["local"]))
    assert result["global"][0]["key"] == "lag_1"


def test_business_findings_use_coverage_matched_days_and_same_series_promotions():
    rows = []
    for i in range(56):
        day = START + timedelta(days=i)
        recent = i >= 28
        rows += [
            Sale(i * 2 + 2, day, "A", 20 if recent else 10, "North", "Food", None, recent),
            Sale(i * 2 + 3, day, "A", 8 if recent else 4, "South", "Food", None, recent),
        ]
    index = SalesIndex(tuple(rows), tuple(row.day for row in rows), 0)
    body = business_report(index, Filters(), rows[-1].day, {"promotion": "promo", "store_id": "store"})
    by_id = {item["key"]: item for item in body["findings"]}
    assert by_id["demand-change"]["title"] == "Increasing demand"
    assert by_id["demand-change"]["evidence"][0]["value"] == 14
    assert by_id["promotion"]["evidence"][0]["value"] == 2 and "observational" in by_id["promotion"]["limitations"]
    assert by_id["stores"]["evidence"][2]["value"] == 56
    sparse = business_report(index, Filters(start=START + timedelta(days=45)), rows[-1].day, {})
    assert sparse["findings"] == []
    assert business_report(index, Filters(product="missing"), rows[-1].day, {})["summary"]["mean"] is None


def test_business_decline_variability_and_outliers_require_actual_values():
    end = START + timedelta(days=55)
    rows = tuple(Sale(i, START + timedelta(days=i), "A", 100 if i == 0 else 10 if i < 28 else 3,
                      "N", "Food", None) for i in range(56))
    findings = business_report(SalesIndex(rows, tuple(row.day for row in rows), 0), Filters(), end, {})["findings"]
    assert {item["key"] for item in findings} >= {"demand-change", "volatility", "outliers"}
    assert findings[0]["title"] == "Decreasing demand"
    assert "2025-01-01" in next(item for item in findings if item["key"] == "outliers")["evidence"][-1]["value"]


def test_model_insights_matches_forecast_and_holdout_for_activated_csv(client):
    assert client.get(API).json() == {"dataset": None}
    csv = ("date,sku,units,store\n" + "".join(
        f"{START + timedelta(days=i)},A,{4 if i < 28 else 8},N\n" for i in range(56))).encode()
    draft = upload(client, csv)
    validated = validate(client, draft, draft["preview"]["suggested_mapping"])
    assert activate(client, validated).status_code == 200
    scope = {"version": 1, "product": "A", "store": "N"}
    run = client.post("/api/models/runs", json=scope)
    assert run.status_code == 202
    request = {**scope, "run_id": run.json()["id"], "model": "ridge"}
    response = client.post(API + "/model", json=request)
    assert response.status_code == 200, response.text
    explained = response.json()
    assert explained["method"] == "Linear contribution" and explained["reference"]["count"] == 56
    assert explained["holdout"]["metrics"]["observations"] == 11
    generated = client.post("/api/forecasts", json={**request, "horizon": 7}).json()
    assert explained["prediction"] == generated["points"][0]["forecast"]
    assert explained["target_date"] == generated["points"][0]["date"]
    assert explained["model"]["artifact_version"] == generated["model"]["artifact_version"]
    business = client.post(API, json={**scope, "lookback": 90}).json()
    assert business["findings"][0]["title"] == "Increasing demand"
    assert client.post(API + "/model", json={**request, "product": "unknown"}).status_code == 404
    assert client.post(API + "/model", json={**request, "version": 2}).status_code == 409

