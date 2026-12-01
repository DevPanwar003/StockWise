import math
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pytest
from scipy.stats import norm
from sqlalchemy.orm import Session

from stockwise.db import ModelRun, PlanningForecast, database_engine
from stockwise.planning_forecasts import series_id
from stockwise.demand import Sale, SalesIndex
from stockwise.features import build_index
from stockwise.forecasting import BASELINE_FEATURES
from stockwise.forecast_studio import project
from stockwise.replenishment import product_policy
from stockwise.safety_calibration import baseline_total, calibrate, rolling_errors
from tests.isolation import PREFIX, migrate_test_database
from tests.test_ingestion import client  # noqa: F401
from tests.test_inventory_snapshots import activate_sales

START = date(2024, 1, 1)
KEY = ("A", "N")


def index_of(values, other=None):
    rows = tuple(Sale(i + 2, START + timedelta(days=i), "A", float(value), store, None, None, None)
                 for store, history in (("N", values), ("S", other or []))
                 for i, value in enumerate(history) if value is not None)
    return build_index(SalesIndex(rows, tuple(row.day for row in rows), 0))


def blocks(errors, horizon=1):
    return tuple((START.toordinal() + i * horizon, float(error)) for i, error in enumerate(errors))


def test_independent_normal_reference():
    assert norm.ppf(.95) == pytest.approx(1.64485362695)
    assert norm.ppf(.95) * 3 * math.sqrt(15) == pytest.approx(19.111472)


@pytest.mark.parametrize("kind", list(BASELINE_FEATURES))
def test_fixed_origin_future_actuals_only_change_outcome(kind):
    history = list(range(1, 8))
    start = START.toordinal() + len(history)
    model = {"kind": kind, "feature": BASELINE_FEATURES[kind]}
    # Naive forecasts [7, 7], seasonal [1, 2], moving average [4, 31/7].
    expected_prediction = {"naive": 14, "seasonal_naive": 3, "moving_average": 59 / 7}[kind]
    first = rolling_errors(index_of(history + [7, 7]), KEY, start, start + 1, 2, model)
    second = rolling_errors(index_of(history + [50, 60], [999] * 9), KEY, start, start + 1, 2, model)
    assert first[0] == second[0] == 1
    assert first[1][0] == pytest.approx((start - 1, 14 - expected_prediction))
    assert second[1][0] == pytest.approx((start - 1, 110 - expected_prediction))
    assert rolling_errors(index_of(history + [50, None]), KEY, start, start + 1, 2, model) == (0, ())
    assert rolling_errors(index_of(history + [50, 60]), ("B", "N"), start, start + 1, 2, model) == (0, ())


@pytest.mark.parametrize("kind", list(BASELINE_FEATURES))
@pytest.mark.parametrize("gap", [None, 5])
def test_fast_holdout_replay_matches_deployed_projection(kind, gap):
    history = [i if i != gap else None for i in range(10)]
    index = index_of(history + [999] * 30)
    origin = START.toordinal() + 9
    feature = BASELINE_FEATURES[kind]
    payload = {"kind": kind, "feature": feature}
    expected = project(index, KEY, origin, 30, payload, None, [], include_intervals=False)
    value = baseline_total(index.series[KEY], origin, 30, feature)
    total = expected["summary"]["total"]
    assert value is None if total is None else value == pytest.approx(total)


def test_overlapping_candidates_count_once_per_disjoint_window():
    start = START.toordinal() + 7
    count, sample = rolling_errors(index_of(list(range(35))), KEY, start, start + 27, 7,
                                   {"kind": "naive", "feature": "lag_1"})
    assert count == 22
    assert len(sample) == 4
    assert [error for _, error in sample] == [28.] * 4


@pytest.mark.parametrize("demand", [0, 20])
def test_perfect_constant_demand_has_no_statistical_buffer(demand):
    start = START.toordinal() + 7
    count, sample = rolling_errors(index_of([demand] * 77), KEY, start, start + 69, 2,
                                   {"kind": "naive", "feature": "lag_1"})
    result = calibrate(2, .95, count, sample)
    assert result["usable_blocks"] == 35 and result["units"] is None
    assert "too little variation" in result["reason"]
    if demand == 0:
        row = product_policy({"units": 0}, [0.] * 4, [], 2, 2, .95, {"safety_stock": 0},
                             {"cents": 0, "source": "configured"}, calibration={})
        assert row["suggested_units"] == 0
        assert row["protection_calibration"]["method"] == "manual"
        assert row["safety_stock"] == 0


@pytest.mark.parametrize("rho", [.85, -.85])
def test_dependent_blocks_are_screened(rho):
    rng = np.random.default_rng(11)
    errors = np.zeros(100)
    for i, value in enumerate(rng.normal(0, 3, 99), 1):
        errors[i] = rho * errors[i - 1] + value
    assert abs(np.corrcoef(errors[1:], errors[:-1])[0, 1]) > .4
    if rho > 0:
        ratio = 1 + 2 * sum((1 - k / 15) * rho**k for k in range(1, 15))
        assert ratio > 5
    selected = calibrate(4, .95, 100, blocks(errors, 4))
    assert selected["units"] is None and "dependence" in selected["reason"]


@pytest.mark.parametrize("distribution", ["normal", "heavy_tail", "intermittent"])
def test_signed_empirical_rank_handles_bias_and_nonnormal_errors(distribution):
    rng = np.random.default_rng(122)
    errors = {
        "normal": rng.normal(0, 3, 120),
        "heavy_tail": rng.standard_t(3, 120),
        "intermittent": (rng.random(120) < .10) * rng.integers(1, 50, 120),
    }[distribution]
    base = calibrate(3, .95, 120, blocks(errors, 3))
    shifted = calibrate(3, .95, 120, blocks(errors + 8, 3))
    assert shifted["method"] == "empirical"
    assert shifted["units"] == pytest.approx(sorted(errors)[114] + 8)
    assert shifted["units"] == pytest.approx(base["units"] + 8)
    assert calibrate(3, .95, 120, blocks(errors - 100, 3))["units"] == 0
    assert calibrate(3, .95, 120, blocks(errors + 8, 3)) == shifted
    assert calibrate(3, .99, 60, blocks(errors[:60], 3))["units"] is None


@pytest.mark.parametrize("error", [math.nan, math.inf, -math.inf, True, None, 2**60])
def test_invalid_block_evidence_fails_closed(error):
    sample = ((START.toordinal(), error),)
    assert calibrate(1, .95, 1, sample)["units"] is None
    assert "invalid" in calibrate(1, .95, 1, sample)["reason"]


@pytest.mark.parametrize("horizon, target", [(0, .95), (True, .95), (1, True), (61, .95), (1, math.nan), (1, 1.)])
def test_invalid_request_evidence_is_serializable(horizon, target):
    result = calibrate(horizon, target, 0, ())
    assert result["units"] is None
    assert type(result["horizon"]) is int
    assert result["service_target"] is None or math.isfinite(result["service_target"])


def test_overlap_and_evidence_identity():
    sample = blocks(range(20), 1)
    invalid = calibrate(2, .95, 20, sample)
    assert "overlapping" in invalid["reason"]
    first = calibrate(1, .95, 20, sample, ("artifact-one",))
    second = calibrate(1, .95, 20, sample, ("artifact-two",))
    assert first["evidence_digest"] != second["evidence_digest"]
    assert first["units"] is None and second["units"] is None


@pytest.fixture
def settings():
    with TemporaryDirectory(prefix=PREFIX) as root:
        yield migrate_test_database(Path(root))


def test_planning_api_uses_separate_horizons_and_revalidates_calibration_on_export(client, settings):
    rng = np.random.default_rng(15)
    sales = activate_sales(client, "date,sku,store,units,inventory\n" + "".join(
        f"{START + timedelta(days=i)},A,N,{demand},0\n"
        for i, demand in enumerate(rng.integers(5, 50, 1600))))
    body = {"version": sales["version"], "lead_days": 2, "review_days": 2, "service_level": .95}
    scope = {"version": body["version"], "product": "A", "store": "N"}
    response = client.post("/api/models/runs", json=scope)
    assert response.status_code == 202
    run_id = response.json()["id"]
    assert client.post(f"/api/models/runs/{run_id}/selection", json={"model": "naive"}).status_code == 200
    planned = client.post("/api/replenishment", json=body)
    assert planned.status_code == 200, planned.text
    plan = planned.json()
    row = plan["rows"][0]
    lead, protection = row["lead_calibration"], row["protection_calibration"]
    assert (lead["horizon"], protection["horizon"]) == (2, 4)
    assert lead["method"] == protection["method"] == "empirical", (lead["reason"], protection["reason"])
    assert lead["usable_blocks"] > protection["usable_blocks"] >= 20
    assert row["reorder_point"] == pytest.approx(row["lead_time_demand"] + lead["units"])
    assert row["target_inventory"] == pytest.approx(row["lead_time_demand"] + row["review_demand"] + protection["units"])
    assert row["planned_units"] > 0
    risk = client.post("/api/inventory-risk", json={**body, "horizon": 14}).json()["rows"][0]
    assert risk["safety_calibration"] == lead
    export_body = {"inputs": body, "evidence": plan["evidence"]}
    response = client.post("/api/replenishment/export", json=export_body)
    assert response.status_code == 200
    assert lead["evidence_digest"] in response.text and protection["evidence_digest"] in response.text
    engine = database_engine(settings.database_url)
    try:
        with Session(engine) as session:
            run = session.get(ModelRun, run_id)
            saved = run.result
            start = date.fromisoformat(saved["windows"]["test"]["start"]) + timedelta(days=8)
            windows = {**saved["windows"], "test": {**saved["windows"]["test"], "start": start.isoformat()}}
            run.result = {**saved, "windows": windows}
            session.commit()
    finally:
        engine.dispose()
    rejected = client.post("/api/replenishment/export", json=export_body)
    assert rejected.status_code == 409
    assert rejected.json()["detail"]["code"] == "forecast_changed"

    forecast = {**scope, "run_id": run_id, "model": "naive", "horizon": 7}
    assert client.post("/api/forecasts/save", json=forecast).status_code == 200
    engine = database_engine(settings.database_url)
    try:
        with Session(engine) as session:
            stored = session.get(PlanningForecast, series_id(body["version"], KEY))
            stored.origin = 0
            session.commit()
    finally:
        engine.dispose()
    result = client.post("/api/replenishment", json=body)
    assert result.status_code == 200
    invalid = result.json()["rows"][0]
    assert "origin is invalid" in invalid["forecast_note"]
    assert invalid["protection_calibration"]["method"] == "unavailable"
    assert invalid["suggested_units"] is None
