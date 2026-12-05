import importlib.util
import json
import math
from datetime import date, timedelta
from uuid import uuid4

import numpy as np
import pytest
from tests.isolation import LoopbackClient as TestClient
from sqlalchemy.orm import Session

from tests.isolation import create_app
from stockwise.db import ModelRun, database_engine
from stockwise.demand import Sale, SalesIndex
from stockwise.features import build_index
from stockwise.forecasting import (
    FEATURES, MODELS, feature_matrix, fit, metrics, predict, prepare, recommend, smooth, split_dates, train,
)
from tests.test_ingestion import activate, client, settings, upload, validate  # noqa: F401

START = date(2024, 1, 1)
KEY = ("A", "N")


def sales(count, transform=lambda index, y: y):
    rows = tuple(Sale(i + 2, START + timedelta(days=i), *(
        KEY[0], transform(i, float(8 + 2 * (i % 7) + i // 9)), KEY[1], "Food", 5., False,
    )) for i in range(count))
    return build_index(SalesIndex(rows, tuple(row.day for row in rows), 0))


def test_chronological_split_and_metrics():
    days = tuple(range(100, 200))
    split = split_dates(days)
    assert (split.train_end, split.validation_end) == (60, 80)
    assert max(days[:split.train_end]) < min(days[split.train_end:split.validation_end])
    assert max(days[split.train_end:split.validation_end]) < min(days[split.validation_end:])
    with pytest.raises(ValueError):
        split_dates(tuple(reversed(days)))
    with pytest.raises(ValueError):
        split_dates(days[:10])
    error = metrics([0, 4, 2], [2, 3, 2])
    assert error == {"mae": 1., "rmse": math.sqrt(5 / 3), "wape": .5, "bias": 1 / 3, "observations": 3}
    assert metrics([0, 0], [0, 2])["wape"] is None
    assert metrics([1e-320], [1])["wape"] is None
    with pytest.raises(ValueError):
        metrics([1], [math.nan])


def test_preprocessing_fit_isolated_and_smoothing_predict_before_update():
    trained, medians = prepare(np.array([[1, np.nan], [3, 10.]]))
    out, persisted = prepare(np.array([[np.nan, 2000.]]), medians)
    assert trained.tolist() == [[1., 10., 0., 1.], [3., 10., 0., 0.]]
    assert out.tolist() == [[2., 2000., 1., 0.]] and persisted == [2., 10.]
    points, _ = smooth([9, 20], .5, state=3)
    assert points == [3, 6]


def test_forecast_inputs_exclude_target_and_later_sales():
    initial = sales(120)
    changed = sales(120, lambda i, y: y if i < 70 else y + 10_000)
    days = initial.series[KEY].ordered[:71]
    np.testing.assert_allclose(feature_matrix(initial, KEY, days, None), feature_matrix(changed, KEY, days, None),
                               equal_nan=True)


def test_forecast_fit_reproducible_and_validation_unchanged_by_test_labels():
    count = 112
    initial = sales(count)
    boundary = split_dates(initial.series[KEY].ordered).validation_end
    changed = sales(count, lambda i, y: y if i < boundary else y + 100)
    errors = []
    artifacts = {}
    def save(key, document):
        artifacts[key] = json.loads(json.dumps(document, allow_nan=False))
        return key
    def log(*args):
        errors.append(args)
    result = train(initial, KEY, 42, None, save, log)
    second = train(changed, KEY, 42, None, save, log)
    assert not errors
    assert result["recommended"] == second["recommended"]
    assert result["windows"] == second["windows"]
    assert "ridge" in artifacts and "forest" in artifacts and "ses" in artifacts
    for original, modified in zip(result["models"], second["models"]):
        assert original["validation"] == modified["validation"]
        assert original["validation_points"] == modified["validation_points"]
    naive = result["models"][0]
    assert naive["test"] != second["models"][0]["test"]
    assert naive["validation"]["observations"] == result["windows"]["validation"]["observations"]
    x = feature_matrix(changed, KEY, (changed.series[KEY].ordered[-1] + 1,), None)
    assert predict(artifacts["naive"], x)[0] == changed.series[KEY].days[changed.series[KEY].ordered[-1]].units
    for key in ("ridge", "forest"):
        modified = next(row for row in second["models"] if row["model"] == key)
        assert predict(artifacts[key], x)[0] == pytest.approx(modified["next_day"]["forecast"])


def test_recommendation_requires_a_complete_distinct_comparison():
    a = {"model": "naive", "status": "trained", "validation": {"mae": 1, "rmse": 3}, "test": {"mae": 90}}
    b = {"model": "ridge", "status": "trained", "validation": {"mae": 1, "rmse": 4}, "test": {"mae": 0}}
    assert recommend([a]) is None
    assert recommend([a, {**b, "validation": None}]) is None
    assert recommend([a, {**b, "validation": a["validation"]}]) is None
    assert recommend([a, b]) == "naive"


def test_sparse_competition_does_not_compare_mismatched_dates():
    source = sales(70)
    keep = tuple(row for i, row in enumerate(source.observed) if i % 2 == 0)
    series = source.series[KEY]
    for day in list(series.days):
        if (day - START.toordinal()) % 2:
            del series.days[day]
    series.ordered = tuple(series.days)
    result = train(source, KEY, 42, None, lambda *_: "saved", lambda *_: pytest.fail("Unexpected model error"))
    rows = {item["model"]: item for item in result["models"]}
    assert source.observed[0] == keep[0]
    assert "missing" in rows["naive"]["reason"]
    assert "consecutive" in rows["ses"]["reason"] or "training days" in rows["ses"]["reason"]
    assert result["recommended"] is None


@pytest.mark.skipif(importlib.util.find_spec("xgboost") is None, reason="optional XGBoost dependency")
def test_xgboost_native_json_round_trip():
    data = sales(180)
    dates = data.series[KEY].ordered
    x = feature_matrix(data, KEY, dates, None)
    y = np.asarray([data.series[KEY].days[day].units for day in dates])
    model = next(item for item in MODELS if item.key == "xgboost")
    document = fit(model, x[:110], y[:110], 42)
    estimates = predict(json.loads(json.dumps(document, allow_nan=False)), x[110:120])
    assert len(estimates) == 10 and all(item is not None and item >= 0 for item in estimates)


def test_api_persists_and_verifies_model_artifact(client, settings):
    assert client.get("/api/models/runs").json()["dataset"] is None
    content = "date,sku,units,store\n" + "".join(
        f"{START + timedelta(days=i)},A,{10 + i % 7},N\n" for i in range(35)
    )
    draft = upload(client, content.encode())
    validated = validate(client, draft, draft["preview"]["suggested_mapping"])
    assert activate(client, validated).status_code == 200
    assert client.post("/api/models/runs", json={"version": 9, "product": "A", "store": "N"}).status_code == 409
    start = client.post("/api/models/runs", json={"version": 1, "product": "A", "store": "N"})
    assert start.status_code == 202, start.text
    run_id = start.json()["id"]
    path = f"/api/models/runs/{run_id}"
    interrupted = str(uuid4())
    engine = database_engine(settings.database_url)
    with Session(engine) as session:
        session.add(ModelRun(id=interrupted, dataset_version=1, product="A", store="N", seed=42,
                             pipeline_version="1", status="running"))
        session.commit()
    engine.dispose()
    with TestClient(create_app(settings)) as reopened:
        stale = reopened.get(f"/api/models/runs/{interrupted}").json()
        assert stale["status"] == "failed" and "restarted" in stale["error"]
        response = reopened.get(path)
        assert response.json()["status"] == "completed", response.text
        result = response.json()["result"]
        assert result["windows"]["validation"]["observations"] == 7
        assert result["recommended"] == "seasonal_naive"
        assert reopened.post(path + "/selection", json={"model": "forest"}).status_code == 422
        assert reopened.post(path + "/selection", json={"model": "seasonal_naive"}).status_code == 200
        estimate = reopened.get(path + "/forecast")
        assert estimate.status_code == 200 and estimate.json()["forecast"] == 10
        artifact = settings.storage / "models" / run_id / "seasonal_naive.json"
        assert json.loads(artifact.read_text(encoding="utf-8"))["dataset_version"] == 1
        artifact.write_text('{"tampered":true}', encoding="utf-8")
        assert reopened.get(path + "/forecast").status_code == 409


def test_failed_estimator_is_visible_and_next_run_can_recover(monkeypatch):
    from stockwise import forecasting

    source = sales(112)
    original = forecasting.fit
    def failed(model, x, y, seed):
        if model.key == "forest":
            raise ValueError("Controlled estimator failure")
        return original(model, x, y, seed)

    failures = []
    with monkeypatch.context() as patch:
        patch.setattr(forecasting, "fit", failed)
        result = train(source, KEY, 42, None, lambda *_: "saved", lambda *error: failures.append(error))
    rows = {item["model"]: item for item in result["models"]}
    assert rows["forest"]["status"] == "failed" and rows["forest"]["validation"] is None
    assert rows["ridge"]["status"] == "trained" and failures[0][:2] == ("forest", "validation")
    recovered = train(source, KEY, 42, None, lambda *_: "saved", lambda *_: pytest.fail("Retry failed"))
    assert next(row for row in recovered["models"] if row["model"] == "forest")["status"] == "trained"
