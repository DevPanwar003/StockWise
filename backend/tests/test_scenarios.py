import random
from datetime import date, timedelta

import pytest
from tests.isolation import LoopbackClient as TestClient

from tests.isolation import create_app
from stockwise.scenarios import run, side, simulate
from tests.test_ingestion import activate, client, settings, upload, validate  # noqa: F401

API = "/api/scenarios"
START = date(2025, 1, 1)
POLICY = {"lead_days": 2, "review_days": 3, "service_level": .95,
          "safety_policy": "manual", "manual_safety": 0, "budget": None}


def entity(stock=20, price=2, cost=100, forecast=None, errors=()):
    return {"product": "A", "store": "N", "stock": {"units": stock}, "cost": {"cents": cost, "source": "configured" if cost is not None else "unavailable"},
            "model": None, "forecast_note": "fixture", "selling_price": price, "price_date": None,
            "forecast": [10.] * 30 if forecast is None else forecast, "errors": errors}


def test_inventory_arithmetic_respects_receipt_timing_and_missed_sales():
    result = simulate(20, 30, 2, [10.] * 30, 2)
    assert result == {"ending_inventory": 0., "missed_units": 250., "first_unmet_day": 6, "potential_revenue": 100.}
    zero = simulate(0, 20, 1, [10.] * 30, None)
    assert zero["first_unmet_day"] == 1 and zero["missed_units"] == 280
    assert zero["potential_revenue"] is None


def test_demand_discount_and_budget_are_separate_explicit_inputs():
    left = POLICY
    result = run([entity()], left, left, 100, 0, 25)
    by_key = {row["key"]: row for row in result["comparison"]}
    assert by_key["forecast_units"]["difference"] == 300
    assert by_key["planned_order"]["difference"] == 30
    assert by_key["purchase_cost"]["difference"] == 30
    assert by_key["potential_revenue"]["modified"]["value"] == 120
    assert by_key["potential_revenue"]["difference"] == 20
    discount_only = run([entity()], left, left, 0, 0, 25)
    assert discount_only["comparison"][0]["difference"] == 0
    limited = side([entity()], {**left, "budget": 0})
    assert limited["rows"][0]["planned_order"] == 0 and limited["rows"][0]["missed_units"] == 280
    assert limited["budget"]["optimization"] == "optimal"
    both = side([entity()], left, demand_pct=10, lift_pct=20)
    assert both["rows"][0]["forecast_units"] == pytest.approx(396)


def test_unknown_inputs_and_complete_portfolio_coverage():
    result = side([entity(), {**entity(stock=None, price=None), "product": "B"}], POLICY)
    assert result["metrics"]["forecast_units"] == {"value": 600., "covered": 2}
    assert result["metrics"]["stockout_series"] == {"value": None, "covered": 1}
    assert result["metrics"]["potential_revenue"]["value"] is None
    assert side([entity(forecast=[1.] * 29)], POLICY)["rows"][0]["ending_inventory"] is None
    unpriced = side([entity(price=None, cost=None)], POLICY)
    assert unpriced["rows"][0]["purchase_cost"] is None and unpriced["rows"][0]["potential_revenue"] is None
    no_buffer = side([entity()], {**POLICY, "safety_policy": "holdout"})
    assert no_buffer["rows"][0]["planned_order"] is None and no_buffer["rows"][0]["missed_units"] is None


def test_lead_review_service_and_safety_policies_change_the_respective_calculation():
    rng = random.Random(11)
    errors = [{"date": str(START + timedelta(days=i)), "actual": 20 + rng.gauss(0, 2),
               "forecast": 20.} for i in range(150)]
    policy = {**POLICY, "safety_policy": "holdout"}
    base = side([entity(errors=errors)], policy)["rows"][0]
    service = side([entity(errors=errors)], {**policy, "service_level": .99})["rows"][0]
    lead = side([entity(errors=errors)], {**policy, "lead_days": 3})["rows"][0]
    review = side([entity(errors=errors)], {**policy, "review_days": 5})["rows"][0]
    assert service["safety_stock"] > base["safety_stock"]
    assert lead["lead_time_demand"] > base["lead_time_demand"]
    assert review["suggested_order"] > base["suggested_order"]
    assert side([entity(errors=errors)], POLICY)["rows"][0]["safety_stock"] == 0


def test_saved_snapshot_reopens_and_compares_exact_artifact_basis(client, settings):
    assert client.get(API).json() == {"dataset": None, "saved": []}
    rows = ("date,sku,store,units,inventory,price\n" +
            "".join(f"{START + timedelta(days=i)},A,N,{10 + i % 7},40,6\n" for i in range(35))).encode()
    draft = upload(client, rows)
    checked = validate(client, draft, draft["preview"]["suggested_mapping"])
    assert activate(client, checked).status_code == 200
    assert client.post("/api/models/runs", json={"version": 1, "product": "A", "store": "N"}).status_code == 202
    policy = {**POLICY, "lead_days": 7, "review_days": 7, "manual_safety": 5}
    request = {"version": 1, "baseline": policy, "modified": policy, "unit_cost": "2.00",
               "use_observed_price": True, "discount_pct": 10}
    response = client.post(API + "/simulate", json=request)
    assert response.status_code == 200, response.text
    first = response.json()
    evidence = first["result"]["sources"][0]
    assert evidence["stock"]["units"] == 40
    assert evidence["selling_price"] == 6 and evidence["model"]["name"] == "Seasonal naive"
    assert len(evidence["forecast"]) == 30 and first["result"]["dataset"]["sha256"]
    assert client.get(API + "/" + first["id"]).status_code == 404
    assert client.post(API + "/" + first["id"] + "/save", json={"name": "Discount only"}).status_code == 200
    second = client.post(API + "/simulate", json={**request, "demand_pct": 20}).json()
    assert client.post(API + "/" + second["id"] + "/save", json={"name": "Demand lift"}).status_code == 200
    third = client.post(API + "/simulate", json={**request, "use_observed_price": False}).json()
    assert client.post(API + "/" + third["id"] + "/save", json={"name": "Different basis"}).status_code == 200
    with TestClient(create_app(settings)) as reopened:
        loaded = reopened.get(API + "/" + first["id"]).json()
        assert loaded["name"] == "Discount only" and loaded["result"] == first["result"]
        compared = reopened.post(API + "/compare", json={"baseline_id": first["id"], "modified_id": second["id"]})
        assert compared.status_code == 200, compared.text
        assert compared.json()["comparison"][0]["difference"] == pytest.approx(77)
        incompatible = reopened.post(API + "/compare", json={"baseline_id": first["id"], "modified_id": third["id"]})
        assert incompatible.status_code == 422
        assert reopened.post(API + "/simulate", json={**request, "baseline": {**policy, "manual_safety": None}}).status_code == 422
