import pytest
from fastapi import HTTPException

from stockwise.replenishment import apply_budget, finalize, product_policy
from stockwise.replenishment_api import matching_plan_keys
from tests.test_replenishment_export import trained  # noqa: F401
from tests.test_ingestion import activate, client, settings, upload, validate  # noqa: F401

API = "/api/replenishment"
STOCK = {"units": 20.}
COST = {"cents": 250, "source": "configured", "date": None}
UNKNOWN = {"cents": None, "source": "unavailable", "date": None}


@pytest.mark.parametrize(("scope", "expected"), [
    ("SKU-1001 STORE-01", [("SKU-1001", "STORE-01")]),
    ("  sku-1001\tＳＴＯＲＥ-０１  ", [("SKU-1001", "STORE-01")]),
    ("SKU-1001|STORE-01", [("SKU-1001", "STORE-01")]),
    ("SKU-1001 / store-01", [("SKU-1001", "STORE-01")]),
    ("SKU-1001, STORE-01", [("SKU-1001", "STORE-01")]),
    ("SKU-1001 - STORE-01", [("SKU-1001", "STORE-01")]),
    ("SKU 1001 · STORE WEST", [("SKU 1001", "Store West")]),
    ("sku-1001", [("SKU-1001", "STORE-01"), ("SKU-1001", "STORE-02")]),
    ("store-01", [("SKU-1001", "STORE-01"), ("SKU-10010", "STORE-01")]),
    ("store-0", [("SKU-1001", "STORE-01"), ("SKU-1001", "STORE-02"), ("SKU-10010", "STORE-01")]),
    ("SKU-1001 STORE-03", []),
])
def test_purchase_scope_resolves_original_series_keys(scope, expected):
    keys = [("SKU-1001", "STORE-01"), ("SKU-1001", "STORE-02"), ("SKU-10010", "STORE-01"),
            ("SKU 1001", "Store West"), ("NATIONAL", None)]
    assert matching_plan_keys(keys, scope) == expected


def test_exact_pair_spelling_precedes_normalized_collision():
    upper, lower = ("A", "N"), ("a", "n")
    assert matching_plan_keys([upper, lower], "A|N") == [upper]
    with pytest.raises(HTTPException, match="multiple pairs"):
        matching_plan_keys([upper, lower], "Ａ | ｎ")
    assert matching_plan_keys([("National", None)], "national") == [("National", None)]


def test_periodic_review_uses_receipt_stock_and_lost_sales_assumption():
    result = product_policy(STOCK, [10.] * 8, [], 3, 5, .95,
                            {"safety_stock": 5, "minimum_order": 42, "pack_size": 12, "importance": 5}, COST)
    assert result["lead_time_demand"] == 30 and result["review_demand"] == 50
    assert result["reorder_point"] == 35 and result["target_inventory"] == 85
    assert result["target_at_receipt"] == 55 and result["prearrival_shortfall"] == 10
    assert result["projected_before_receipt"] == 0
    assert result["needed_units"] == 55 and result["suggested_units"] == 60
    assert result["estimated_suggested_cost_cents"] == 15_000
    assert result["urgency"] == "Expedite review"
    assert result["priority"] == pytest.approx(50 / 3 + 15 + 20)
    status = finalize([result], None)
    assert status["export_ready"] and result["projected_after_order"] == 60


def test_supplier_constraints_and_unavailable_inputs():
    forecast = [2.] * 7
    assert product_policy(STOCK, forecast, [], 3, 4, .95, {}, UNKNOWN)["suggested_units"] is None
    no_stock = product_policy({"units": None}, forecast, [], 3, 4, .95, {"safety_stock": 0}, UNKNOWN)
    assert no_stock["suggested_units"] is None and no_stock["priority"] is None
    no_forecast = product_policy(STOCK, forecast[:-1], [], 3, 4, .95, {"safety_stock": 0}, UNKNOWN)
    assert no_forecast["suggested_units"] is None
    adequate = product_policy(STOCK, forecast, [], 3, 4, .95, {"safety_stock": 0, "minimum_order": 99}, UNKNOWN)
    assert adequate["suggested_units"] == 0
    impossible = product_policy({"units": 0}, forecast, [], 3, 4, .95,
                                {"safety_stock": 0, "minimum_order": 9, "max_order": 9, "pack_size": 4}, UNKNOWN)
    assert impossible["suggested_units"] is None and "maximum" in impossible["reason"]


def test_budget_optimizer_beats_first_fit_and_excludes_unpriced():
    def option(qty, cost):
        return {"suggested_units": qty, "estimated_suggested_cost_cents": cost, "needed_units": float(qty), "priority": 20}
    rows = [option(70, 60), option(60, 50), option(60, 50), option(200, None)]
    assert apply_budget(rows, 100) == ({1, 2}, "optimal")
    assert apply_budget(rows, None) == ({0, 1, 2, 3}, "not_set")
    assert apply_budget([option(9, 0)], 0) == ({0}, "optimal")


def test_edits_validate_constraints_budget_and_unknown_prices():
    base = {"safety_stock": 5, "pack_size": 10, "minimum_order": 20, "max_order": 100}
    def edited(qty, cost=COST):
        return product_policy(STOCK, [10.] * 8, [], 3, 5, .95, {**base, "order_units": qty}, cost)
    row = edited(31)
    assert finalize([row], 50_000)["edit_errors"] == 1 and row["edit_error"]
    row = edited(50)
    summary = finalize([row], 12_000)
    assert summary["over_budget"] and not summary["export_ready"]
    assert row["planned_units"] == 50 and row["projected_after_order"] == 50
    row = edited(20, UNKNOWN)
    assert not finalize([row], 200)["export_ready"]
    assert finalize([row], None)["export_ready"] and row["planned_cost_cents"] is None


def test_purchase_plan_api_reuses_active_stock_and_model(client):
    from datetime import date, timedelta

    assert client.get(API).json() == {"dataset": None}
    first = date(2025, 1, 1)
    csv = ("date,sku,store,units,inventory,price\n" +
           "".join(f"{first + timedelta(days=i)},A,N,{10 + i % 7},40,6\n" for i in range(35))).encode()
    draft = upload(client, csv)
    version = validate(client, draft, draft["preview"]["suggested_mapping"])
    assert activate(client, version).status_code == 200
    assert client.post("/api/models/runs", json={"version": 1, "product": "A", "store": "N"}).status_code == 202
    assert client.get(API).json()["dataset"]["as_of"] == "2025-02-04"
    body = {"version": 1, "lead_days": 7, "review_days": 7, "service_level": .95,
            "items": [{"product": "A", "store": "N", "safety_stock": 5, "pack_size": 10}]}
    assert client.post(API, json={"version": 1}).status_code == 422
    response = client.post(API, json=body)
    assert response.status_code == 200, response.text
    row = response.json()["rows"][0]
    assert row["lead_time_demand"] == 91 and row["target_at_receipt"] == 96
    assert row["suggested_units"] == 100 and row["planned_units"] == 100
    assert row["forecast_model"]["name"] == "Seasonal naive" and row["stock"]["units"] == 40
    assert row["cost"]["source"] == "unavailable"
    proxy = client.post(API, json={**body, "use_price_proxy": True}).json()["rows"][0]["cost"]
    assert proxy == {"cents": 600, "source": "selling_price_proxy", "date": "2025-02-04"}
    item = {**body["items"][0], "unit_cost": "2.00"}
    limited = client.post(API, json={**body, "budget": "150", "items": [item]}).json()
    assert limited["summary"]["optimization"] == "optimal" and limited["rows"][0]["planned_units"] == 70
    edited = client.post(API, json={**body, "budget": "150", "items": [{**item, "order_units": 70}]}).json()
    assert edited["summary"]["known_cost_cents"] == 14_000 and edited["summary"]["export_ready"]
    assert edited["rows"][0]["plan_status"] == "Manual edit"




@pytest.mark.parametrize("bad", [-1, float("nan"), float("inf"), -float("inf"), True, False, 2**53, 10**400])
def test_rejects_invalid_demand_or_stock_without_recommending(bad):
    demand = product_policy(STOCK, [0, bad], [], 1, 1, .95, {"safety_stock": 0}, COST)
    assert demand["lead_time_demand"] == 0 and demand["review_demand"] is None
    assert demand["needed_units"] is None and demand["suggested_units"] is None
    assert "Forecast evidence is invalid" in demand["reason"]
    stock = product_policy({"units": bad}, [0, 1], [], 1, 1, .95, {"safety_stock": 0}, COST)
    assert stock["projected_before_receipt"] is None and stock["suggested_units"] is None
    assert "Current stock evidence is invalid" in stock["reason"]


def test_distinguishes_zero_missing_and_unsafe_aggregates():
    zero = product_policy({"units": 0}, [0, 0], [], 1, 1, .5,
                          {"safety_stock": 0, "max_order": 0}, {"cents": 0})
    assert zero["review_demand"] == zero["prearrival_shortfall"] == zero["suggested_units"] == 0
    assert zero["purchase_feasibility"] == "not_needed"
    missing = product_policy(STOCK, [0, None], [], 1, 1, .95, {"safety_stock": 0}, COST)
    assert missing["review_demand"] is None and "does not cover" in missing["reason"]
    overflow = product_policy(STOCK, [2**52, 2**52, 0], [], 2, 1, .95, {"safety_stock": 0}, COST)
    assert overflow["lead_time_demand"] is None and overflow["suggested_units"] is None
    target = product_policy(STOCK, [2**52, 2**52], [], 1, 1, .95, {"safety_stock": 0}, COST)
    assert target["target_inventory"] is None and target["suggested_units"] is None
    assert "target is outside" in target["reason"]


@pytest.mark.parametrize("settings", [{"max_order": 0}, {"minimum_order": 5, "max_order": 4},
                                       {"pack_size": 5, "max_order": 4}])
def test_shortage_urgency_survives_supplier_restrictions(settings):
    row = product_policy({"units": 0}, [10, 10], [], 1, 1, .95, {"safety_stock": 0, **settings}, COST)
    assert row["prearrival_shortfall"] == 10 and row["urgency"] == "Expedite review"
    assert row["purchase_feasibility"] == "supplier_restricted" and row["suggested_units"] is None
    finalize([row], None)
    assert row["planned_units"] == 0 and row["plan_status"] == "Supplier restricted"


def test_prearrival_shortage_remains_urgent_when_no_order_is_needed():
    row = product_policy({"units": 0}, [10, 10, 10, 5, 5], [], 3, 2, .95,
                         {"safety_stock": 0, "inbound_units": 25, "inbound_day": 3}, COST)
    assert row["prearrival_shortfall"] == 20 and row["suggested_units"] == 0
    assert row["urgency"] == "Expedite review" and row["purchase_feasibility"] == "not_needed"


@pytest.mark.parametrize(("field", "value"), [("lead_days", True), ("review_days", 0),
                                              ("service_level", "NaN"), ("budget", "Infinity"),
                                              ("lead_days", 10**40), ("items", [{"product": "A", "max_order": False}]),
                                              ("items", [{"product": "A", "safety_stock": "-Infinity"}]),
                                              ("items", [{"product": "A", "unit_cost": True}])])
def test_api_rejects_invalid_numeric_settings(client, field, value):
    body = {"version": 1, "lead_days": 1, "review_days": 1, "service_level": .95, field: value}
    assert client.post(API, json=body).status_code == 422


def test_api_serializes_corrupt_evidence_as_unavailable(client, monkeypatch):
    raw = upload(client, b"date,sku,store,units,stock\n2025-01-01,A,N,10,0\n")
    assert activate(client, validate(client, raw, raw["preview"]["suggested_mapping"])).status_code == 200
    body = {"version": 1, "lead_days": 1, "review_days": 1, "service_level": .95,
            "items": [{"product": "A", "store": "N", "safety_stock": 0}]}
    monkeypatch.setattr("stockwise.replenishment_api.forecast_evidence",
                        lambda *args: ([10, float("nan")], [], None, "fixture"))
    response = client.post(API, json=body)
    assert response.status_code == 200
    row = response.json()["rows"][0]
    assert row["stock"]["units"] == 0 and row["review_demand"] is None
    assert row["urgency"] == "Expedite review" and row["purchase_feasibility"] == "needs_input"
    from stockwise.supply import SupplyContext
    original = SupplyContext.stock
    monkeypatch.setattr(SupplyContext, "stock", lambda *args: {
        **original(*args), "units": float("inf"), "source_units": float("inf"), "inbound_units": True,
    })
    response = client.post(API, json=body)
    assert response.status_code == 200
    row = response.json()["rows"][0]
    assert row["stock"]["units"] is None and row["stock"]["source_units"] is None
    assert row["stock"]["inbound_units"] is None and row["suggested_units"] is None


def test_whole_plan_status_and_export_gate(client, trained):
    from tests.test_replenishment_export import calculate, export

    inputs, _, _ = trained
    item = {**inputs["items"][0], "pack_size": 5, "minimum_order": 5, "max_order": 100, "unit_cost": "2.00"}
    base = {**inputs, "budget": "100.00", "items": [item]}
    def plan(**updates):
        body = {**base, "items": [{**item, **updates}]}
        return body, calculate(client, body)

    valid = calculate(client, base)
    assert valid["summary"]["optimization"] == "optimal"
    assert valid["summary"]["export_ready"]
    body, invalid = plan(order_units=1)
    assert invalid["summary"]["optimization"] == "invalid_input"
    assert not invalid["summary"]["export_ready"] and export(client, body, invalid).status_code >= 400
    _, blocked = plan(order_units=100)
    assert blocked["summary"]["optimization"] == "commitment_blocked" and not blocked["summary"]["export_ready"]
    _, missing = plan(unit_cost=None)
    assert missing["summary"]["optimization"] == "incomplete_evidence" and not missing["summary"]["export_ready"]
    _, unpriced = plan(unit_cost=None, order_units=5)
    assert unpriced["summary"]["optimization"] == "incomplete_evidence" and not unpriced["summary"]["export_ready"]
    assert client.post(API, json={**base, "items": [{**item, "order_units": -1}]}).status_code == 422
