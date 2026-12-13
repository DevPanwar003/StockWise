import math
import random
from datetime import date, timedelta
from statistics import stdev

import pytest
from scipy import stats

from stockwise.features import DailyObservation, Series
from stockwise.inventory_risk import evaluate, safety_buffer, stock_at
from tests.test_ingestion import activate, client, settings, upload, validate  # noqa: F401

DAY = date(2025, 2, 4)
AS_OF = DAY.toordinal()
API = "/api/inventory-risk"


def holdout(size=150):
    generator = random.Random(11)
    return [{"date": (date(2024, 1, 1) + timedelta(days=i)).isoformat(),
             "actual": 20 + generator.gauss(0, 2), "forecast": 20.} for i in range(size)]


def observed(units):
    return stock_at({AS_OF: {units}}, None, AS_OF, False, True)


def test_stock_provenance_and_estimate_require_actual_evidence():
    points = {AS_OF - 1: DailyObservation(5, ()), AS_OF: DailyObservation(0, ())}
    series = Series(points, tuple(points))
    same_day = stock_at({AS_OF: {0}}, series, AS_OF, False, True)
    assert same_day["provenance"] == "observed" and same_day["units"] == 0
    stale = {AS_OF - 2: {10.}}
    assert stock_at(stale, series, AS_OF, False, True)["units"] is None
    estimate = stock_at(stale, series, AS_OF, True, True)
    assert (estimate["provenance"], estimate["units"], estimate["source_units"]) == ("estimated", 5, 10)
    assert stock_at(stale, Series({}, ()), AS_OF, True, True)["units"] is None
    assert stock_at(stale, series, AS_OF, True, True, {AS_OF})["units"] is None
    assert stock_at({AS_OF - 2: {2.}}, series, AS_OF, True, True)["units"] is None
    assert stock_at({AS_OF - 8: {100.}}, series, AS_OF, True, True)["units"] is None
    conflict = stock_at({AS_OF: {10, 9}, AS_OF - 1: {11}}, series, AS_OF, True, True)
    assert conflict["provenance"] == "unavailable" and "conflicting" in conflict["reason"]
    assert stock_at({}, series, AS_OF, True, False)["units"] is None


def test_safety_stock_uses_service_lead_time_and_error_screening():
    errors = holdout()
    expected = stats.norm.ppf(.95) * stdev(row["actual"] - row["forecast"] for row in errors) * math.sqrt(7)
    buffer, count, _ = safety_buffer(errors, 7, .95)
    assert count == 150 and buffer == pytest.approx(expected)
    assert safety_buffer(errors, 7, .99)[0] > buffer
    assert safety_buffer(errors, 14, .95)[0] == pytest.approx(buffer * math.sqrt(2))
    assert safety_buffer(errors[:7], 7, .95)[0] is None
    assert safety_buffer(errors[:30] + errors[31:], 7, .95)[0] is None
    assert safety_buffer([{**row, "actual": row["actual"] + 20} for row in errors], 7, .95)[0] is None


def test_classifications_and_health_follow_exposed_policy():
    demand = [10.] * 30
    errors = holdout()
    urgent = evaluate(observed(70), demand, errors, AS_OF, 7, .95)
    assert urgent["risk"] == "stockout"
    assert urgent["stockout_date"] == "2025-02-11"
    assert urgent["days_of_supply"] == 7 and urgent["lead_time_demand"] == 70
    assert urgent["forecast_demand"] == 300 and urgent["average_daily_demand"] == 10
    assert urgent["reorder_point"] == pytest.approx(70 + urgent["safety_stock"])
    assert urgent["health"] == pytest.approx(100 * 70 / urgent["reorder_point"])
    below = evaluate(observed(70 + urgent["safety_stock"] / 2), demand, errors, AS_OF, 7, .95)
    assert below["risk"] == "below_reorder"
    normal = evaluate(observed(150), demand, errors, AS_OF, 7, .95)
    assert normal["risk"] == "balanced" and normal["health"] == 100
    excess = evaluate(observed(600), demand, errors, AS_OF, 7, .95)
    assert excess["risk"] == "overstock"
    assert excess["health"] == pytest.approx(100 * excess["overstock_threshold"] / 600)


def test_missing_forecasts_and_zero_demand_stay_distinct():
    missing = evaluate(observed(10), [None, 50.] + [1.] * 28, holdout(), AS_OF, 3, .95)
    assert missing["risk"] == "forecast_unavailable"
    assert missing["stockout_date"] is None and missing["forecast_demand"] is None
    assert evaluate(observed(1), [10.] + [None] * 29, [], AS_OF, 7, .95)["risk"] == "stockout"
    assert evaluate(observed(0), [1.] * 30, [], AS_OF, 7, .95)["stockout_date"] == DAY.isoformat()
    zero = evaluate(observed(1), [0.] * 30, [], AS_OF, 7, .95)
    assert zero["risk"] == "no_demand" and zero["days_of_supply"] is None
    assert evaluate(observed(200), [1.] * 30, [], AS_OF, 7, .95)["risk"] == "buffer_unavailable"


def test_api_assesses_saved_forecast_and_stock_even_if_sales_invalid(client):
    assert client.post(API, json={}).json()["dataset"] is None
    first = date(2025, 1, 1)
    raw = ("date,sku,store,units,inventory\n" +
           "".join(f"{first + timedelta(days=i)},A,N,{10+i%7},40\n" for i in range(35)) +
           "2025-02-04,B,N,invalid,17\n2025-02-04,C,N,1,\n")
    draft = upload(client, raw.encode())
    reviewed = validate(client, draft, draft["preview"]["suggested_mapping"])
    assert activate(client, reviewed).status_code == 200
    result = client.post("/api/models/runs", json={"version": 1, "product": "A", "store": "N"})
    assert result.status_code == 202
    response = client.post(API, json={"lead_days": 7, "service_level": .95})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["dataset"]["as_of"] == "2025-02-04" and payload["matching_series"] == 3
    rows = {row["product"]: row for row in payload["rows"]}
    assert rows["A"]["stock"]["provenance"] == "observed" and rows["A"]["stock"]["units"] == 40
    assert rows["A"]["risk"] == "stockout" and rows["A"]["stockout_date"] == "2025-02-08"
    assert rows["A"]["lead_time_demand"] == 91
    assert rows["B"]["stock"]["units"] == 17 and rows["B"]["risk"] == "forecast_unavailable"
    assert rows["C"]["stock"]["units"] is None and rows["C"]["risk"] == "stock_unavailable"
    scoped = client.post(API, json={"scope": "a", "lead_days": 2, "service_level": .9}).json()
    assert len(scoped["rows"]) == 1 and scoped["rows"][0]["lead_time_demand"] == 21
    assert scoped["rows"][0]["risk"] == "buffer_unavailable"
    pair = {"kind": "pair", "product": "A", "store": "N"}
    exact = client.post(API, json={"version": 1, "selection": pair}).json()
    assert [(row["product"], row["store"]) for row in exact["rows"]] == [("A", "N")]
    assert client.post(API, json={"version": 2, "selection": pair}).status_code == 409
    assert not client.post(API, json={"selection": {**pair, "product": "a"}}).json()["rows"]
    assert client.post(API, json={"lead_days": 40}).status_code == 422





@pytest.mark.parametrize("bad", [-1, True, float("nan"), float("inf"), -float("inf"), 2**53])
def test_invalid_holdout_numeric_evidence_never_calibrates(bad):
    errors = holdout()
    errors[0]["forecast"] = bad
    assert safety_buffer(errors, 7, .95)[0] is None
