import pytest
from fastapi import HTTPException

from stockwise.replenishment import apply_budget, finalize, product_policy
from stockwise.replenishment_api import matching_plan_keys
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
    assert limited["summary"]["optimization"] == "optimal" and limited["rows"][0]["planned_units"] == 0
    edited = client.post(API, json={**body, "budget": "150", "items": [{**item, "order_units": 70}]}).json()
    assert edited["summary"]["known_cost_cents"] == 14_000 and edited["summary"]["export_ready"]
    assert edited["rows"][0]["plan_status"] == "Manual edit"

