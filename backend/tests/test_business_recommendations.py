from stockwise.business_recommendations import prioritized, recommend
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_inventory_snapshots import activate_sales
from tests.test_replenishment_export import calculate, export, trained  # noqa: F401


def recommendation(key=("SKU", "N"), *, on_hand=20, flags=(), unmet=None, first=None, cost=None, excess=None,
                   model=60, simulated=False, signals=(), lead=3):
    review = {"stock": {"units": on_hand, "source_date": "2025-02-01", "source_kind": "simulated" if simulated else "uploaded"},
              "flags": flags, "notes": [], "forecast_units": model, "forecast_status": "ready" if model is not None else "stale",
              "observed_days": 30, "excess_units": excess, "blocked_capital": 45 if excess else None, "zero_streak": 0}
    finance = {"forecast_unmet_units": unmet, "first_unmet_day": first, "estimated_stockout_cost": cost}
    policy = {"monitoring_priority": "High", "review_days": 3, "warnings": []}
    return recommend(key, {"abc": "A", "xyz": "X"}, review, finance, policy, signals, None, "USD", lead)


def test_prioritizes_urgency_then_evidence_and_impact():
    late = recommendation(("B", "N"), first=5, unmet=10, cost=100)
    today = recommendation(("A", "N"), first=1, unmet=1, cost=2)
    costlier = recommendation(("C", "N"), first=1, unmet=2, cost=4)
    demo = recommendation(("D", "N"), first=1, unmet=200, cost=400, simulated=True)
    assert [row["product"] for row in prioritized([late, today, demo, costlier, None])] == ["C", "A", "D", "B"]
    assert demo["quality"] == "limited" and any("simulated" in note for note in demo["warnings"])


def test_one_action_and_one_impact_even_when_alerts_overlap():
    row = recommendation(flags=["dead_stock", "overstock"], first=1, unmet=2, cost=7, excess=10, signals=["bias"])
    assert row["topic"] == "shortage"
    assert row["impact"] == {"value": 7, "currency": "USD", "kind": "assumed_stockout_cost"}
    assert row["evidence"]["excess_units"] == 10
    assert any("bias" in warning for warning in row["warnings"])


def test_stale_missing_and_observed_zero_sales():
    stale = recommendation(on_hand=None, model=None)
    assert (stale["topic"], stale["quality"], stale["impact"]) == ("evidence", "limited", None)
    zero_sales = recommendation(flags=["dead_stock"], model=None)
    assert (zero_sales["topic"], zero_sales["quality"]) == ("excess", "verified")
    assert "forecast" not in zero_sales["why"]
    assert recommendation(unmet=3, first=4, cost=None, lead=None)["urgency"] == "high"


def test_recommendation_api_uses_saved_forecast_and_preserves_export(client, trained):
    body, _, forecast = trained
    assert client.post("/api/forecasts/save", json=forecast).status_code == 200
    original = calculate(client, body)
    scope = {"version": body["version"], "product": "A", "store": "N", "lead_days": 7,
             "stock_thresholds": {"forecast_days": 7}, "currency": "USD", "stockout_penalty": 4}
    response = client.post("/api/insights/recommendations", json=scope)
    assert response.status_code == 200, response.text
    row, = response.json()["rows"]
    assert row["topic"] == "shortage" and row["urgency"] == "critical"
    assert row["evidence"]["forecast_unmet_units"] == 71
    assert row["impact"]["value"] == 284
    assert client.post("/api/insights/recommendations", json={**scope, "store": "n"}).json()["rows"] == []
    assert client.post("/api/insights/recommendations", json={**scope, "currency": None}).status_code == 422
    assert calculate(client, body)["evidence"]["id"] == original["evidence"]["id"]
    assert export(client, body, original).status_code == 200


def test_portfolio_limit_and_scope_use_exact_keys(client):
    dataset = activate_sales(client, "date,sku,store,units\n" + "".join(
        f"2025-01-01,P{index},N,0\n" for index in range(21)))
    scope = {"version": dataset["version"], "store": "N"}
    url = "/api/insights/recommendations"
    result = client.post(url, json=scope).json()
    assert result["limited"] and result["series"] == 21 and result["rows"] == []
    single = client.post(url, json={**scope, "product": "P1"}).json()
    assert single["rows"][0]["product"] == "P1"
    assert single["rows"][0]["evidence"]["observed_sales_days"] == 1


def test_complete_short_forecast_stays_usable_when_advisory_tail_is_partial(client, trained, monkeypatch):
    from stockwise import insights_api

    body, _, _ = trained
    monkeypatch.setattr(insights_api, "forecast_evidence",
                        lambda *args: ([8.] * 7 + [None] * (args[-1] - 7), [], {"status": "partial"}, "partial"))
    scope = {"version": body["version"], "product": "A", "store": "N", "lead_days": 7,
             "stock_thresholds": {"forecast_days": 7}}
    response = client.post("/api/insights/recommendations", json=scope)
    assert response.status_code == 200, response.text
    row, = response.json()["rows"]
    assert row["topic"] == "shortage"
    assert row["evidence"]["forecast_units"] == 56
    assert row["evidence"]["forecast_unmet_units"] == 36
