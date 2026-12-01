import pytest

from stockwise.inventory_policy import PolicyDefaults, recommend_policy
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_inventory_snapshots import activate_sales
from tests.test_replenishment_export import trained  # noqa: F401


def row(**changes):
    return {"abc": "A", "xyz": "X", "xyz_reason": "variability", "cv": 0,
            "observed_days": 60, "coverage": 1., "value": 140, "contribution": .85, **changes}


def policy(classification=None, *, forecasts=(5,) * 12, model=None, drift=(), lead=4, settings=None, defaults=None):
    return recommend_policy(classification or row(), {"pattern": "regular"}, defaults or PolicyDefaults(),
                            forecasts, model or {"status": "ready"}, list(drift), lead, settings or {})


def test_configured_defaults_and_verified_coverage():
    result = policy(defaults=PolicyDefaults(a_review=5, a_service=.97), settings={"unit_cost": 0})
    assert (result["review_days"], result["service_target"], result["monitoring_priority"]) == (5, .97, "High")
    assert result["warnings"] == []
    assert policy(forecasts=(5,) * 6)["service_target"] is None
    assert policy(forecasts=(None,) * 12)["service_target"] is None
    assert policy(model={"status": "stale"})["strategy"] == "Manual exception review"


def test_drift_intermittency_zero_and_missing_valuation_are_explicit():
    shifted = policy(drift=("demand",))
    assert (shifted["review_days"], shifted["service_target"], shifted["strategy"]) == (2, None, "Manual exception review")
    sporadic = policy(row(xyz="Z", xyz_reason="intermittent"))
    assert sporadic["strategy"] == "Periodic review with intermittent-demand forecast checks"
    missing = policy(row(abc=None, value=None, xyz=None, xyz_reason="zero_demand"), lead=None)
    assert missing["service_target"] is None and missing["monitoring_priority"] == "Evidence review"
    assert any("Valuation" in issue for issue in missing["warnings"])
    assert any("zero demand" in issue for issue in missing["warnings"])
    assert policy(row(xyz=None, xyz_reason="insufficient_history"))["service_target"] is None


def test_supplier_bounds_match_pack_rules_and_do_not_authorize_orders():
    restricted = policy(settings={"pack_size": 6, "minimum_order": 7, "max_order": 10})
    assert (restricted["evidence"]["supplier_minimum"], restricted["evidence"]["supplier_maximum"]) == (12, 6)
    assert restricted["strategy"] == "Review supplier constraints" and restricted["service_target"] is None
    assert "planned_units" not in restricted
    capped = policy(settings={"pack_size": 6, "max_order": 8})
    assert any("feasible order cap" in issue for issue in capped["warnings"])


def test_policy_exact_scope_and_purchase_cost_source(client):
    dataset = activate_sales(client, "date,sku,store,units,price\n"
                             "2025-01-01,A,N,2,5\n2025-01-01,A,S,10,5\n2025-01-02,A,N,2,5\n")
    url = "/api/insights/inventory-policy"
    body = {"version": dataset["version"], "target_product": "A", "target_store": "N", "lead_days": 4,
            "thresholds": {"min_days": 2}}
    answer = client.post(url, json=body)
    assert answer.status_code == 200, answer.text
    result = answer.json()
    assert result["evidence"]["observed_days"] == 2
    assert result["evidence"]["value_contribution"] == pytest.approx(20 / 70)
    assert result["evidence"]["forecast"] is None and result["service_target"] is None
    assert client.post(url, json={**body, "store": "S"}).status_code == 404
    assert client.post(url, json={**body, "target_store": None}).status_code == 404
    assert client.post(url, json={**body, "supplier": {"product": "A", "store": "S"}}).status_code == 422
    purchase = client.post(url, json={**body, "basis": "purchase_cost"}).json()
    assert purchase["evidence"]["abc"] is None
    assert any("Valuation" in issue for issue in purchase["warnings"])


def test_policy_uses_verified_forecast_without_changing_purchase_receipt(client, trained):
    from tests.test_replenishment_export import calculate, export

    body, _, forecast = trained
    assert client.post("/api/forecasts/save", json=forecast).status_code == 200
    original = calculate(client, body)
    answer = client.post("/api/insights/inventory-policy", json={
        "version": body["version"], "target_product": "A", "target_store": "N", "lead_days": body["lead_days"],
        "basis": "purchase_cost", "costs": [{"product": "A", "store": "N", "unit_cost": 2}],
        "supplier": body["items"][0], "defaults": {"a_service": .93},
    })
    assert answer.status_code == 200, answer.text
    advice = answer.json()
    assert advice["evidence"]["forecast"]["source"] == "forecast_studio"
    assert advice["evidence"]["forecast_complete"] and advice["service_target"] == .93
    assert calculate(client, body)["evidence"]["id"] == original["evidence"]["id"]
    assert export(client, body, original).status_code == 200
