from datetime import date, timedelta
from decimal import Decimal
from itertools import product
from types import SimpleNamespace

import pytest

from stockwise import joint_network
from stockwise.db import utc_now
from stockwise.joint_network import Site, optimize
from tests.test_ingestion import client  # noqa: F401
from tests.test_inventory_snapshots import API as SNAPSHOTS, activate_sales, selection
from tests.test_stock_transfers import settings  # noqa: F401
from tests.test_supplier_management import API as SUPPLIERS, mapping, quote
from stockwise.joint_scenarios import compare_strategies
from stockwise.multi_supplier_allocation import Offer
from stockwise.scenario_api import Policy, Transfers
from stockwise.scenario_timeline import daily_inventory
from stockwise.stock_transfer_api import Route

DAY = date(2025, 1, 1).toordinal()
BASE = {"lead_days": 1, "review_days": 3, "safety_policy": "manual", "manual_safety": 1}
CARRY, SHORT = Decimal(".10"), Decimal("4")


def fixture():
    sites = {"N": Site(9, [1, 1, 1, 1], {}, 2, DAY), "S": Site(0, [3, 3, 3, 3], {3: 2}, 0, DAY)}
    offers = [Offer("fast", 2, 1, 3, 250, 2), Offer("slow", 2, 1, 3, 100, 3)]
    routes = [Route(donor="N", recipient="S", transit_days=2, minimum=1, capacity=3, transfer_unit_cost=".25")]
    return sites, offers, routes


def exhaustive(sites, offers, route, budget, target):
    candidates = []
    for first, second, move in product(range(0, 7, 2), range(0, 7, 2), range(4)):
        if not offers[0].permits(first) or not offers[1].permits(second):
            continue
        spend = Decimal("2.50") * first + second + Decimal(".25") * move
        if spend > budget:
            continue
        _, n = daily_inventory(sites["N"].stock, sites["N"].demand, {}, {}, {}, move, DAY)
        receipts = {offers[0].arrival: first}
        receipts[offers[1].arrival] = receipts.get(offers[1].arrival, 0) + second
        _, s = daily_inventory(sites["S"].stock, sites["S"].demand, {3: 2}, receipts,
                               {route.transit_days: move}, 0, DAY)
        if move and min(row["closing"] for row in n) < sites["N"].reserve:
            continue
        lost = sum(row["unmet"] for row in n + s)
        if lost > (1 - target) * 16 + 1e-9:
            continue
        holding = Decimal(str(sum(row["closing"] for row in n + s))) * CARRY
        candidates.append(spend + holding + Decimal(str(lost)) * SHORT)
    return min(candidates, default=None)


def run(sites, offers, routes, budget="12", target=.75):
    return optimize(sites, "S", offers, routes, carrying=CARRY, penalty=SHORT, budget=Decimal(budget),
                    target=target, scale=100)


@pytest.mark.parametrize(("budget", "target"), [("12", .75), ("4.50", .75), ("0", .5), ("12", 1.)])
def test_solver_matches_exhaustive_search(budget, target):
    sites, offers, routes = fixture()
    expected = exhaustive(sites, offers, routes[0], Decimal(budget), target)
    result = run(sites, offers, routes, budget, target)
    if expected is None:
        assert result["status"] == "infeasible", result
    else:
        assert result["status"] == "optimal", result
        assert result["metrics"]["total"] == pytest.approx(float(expected))
        assert result["metrics"]["service_attained"] is True
        for daily in result["daily"].values():
            for row in daily:
                assert row["closing"] == pytest.approx(row["opening"] + row["confirmed"] + row["purchased"]
                    + row["transfer_in"] - row["transfer_out"] - row["fulfilled"])


def test_delays_manual_commitments_and_donor_shortages():
    sites, offers, routes = fixture()
    offers[0] = Offer("fast", 2, 1, 3, 250, 4, manual=2)
    planned = run(sites, offers, routes, "12", .7)
    assert planned["status"] == "optimal", planned
    assert planned["orders"][0]["quantity"] == 2 and planned["orders"][0]["arrival_day"] == 4
    assert planned["daily"]["S"][3]["purchased"] >= 2
    assert run(sites, offers, routes, "4.99")["status"] == "infeasible"
    sites["N"] = Site(3, [1, 1, 1, 1], {}, 2, DAY)
    limited = run(sites, offers, routes, "12", .5)
    assert limited["status"] == "optimal" and limited["transfers"] == []
    duplicate = run(sites, offers, routes * 2)
    assert duplicate["status"] == "insufficient_evidence"
    missing_cost = run(sites, offers, [routes[0].model_copy(update={"transfer_unit_cost": None})])
    assert missing_cost["status"] == "insufficient_evidence"


def test_timeout_is_not_optimal_and_fractional_incumbent_is_rejected(monkeypatch):
    sites, offers, routes = fixture()
    original = joint_network.NetworkMatrix.solve

    def timed(model):
        result = original(model)
        return SimpleNamespace(status=1, x=result.x)

    monkeypatch.setattr(joint_network.NetworkMatrix, "solve", timed)
    assert run(sites, offers, routes)["status"] == "feasible_timeout"
    monkeypatch.setattr(joint_network.NetworkMatrix, "solve", lambda _: SimpleNamespace(status=1, x=None))
    assert run(sites, offers, routes)["status"] == "timeout"

    def fractional(model):
        vector = original(model).x.copy()
        vector[2] += .25
        return SimpleNamespace(status=1, x=vector)

    monkeypatch.setattr(joint_network.NetworkMatrix, "solve", fractional)
    assert run(sites, offers, routes)["status"] == "not_verified"


def test_joint_scenario_validates_quotes_without_writes(client):
    today = utc_now().date()
    start = today - timedelta(days=34)
    version = activate_sales(client, "date,sku,store,units\n" + "".join(
        f"{start + timedelta(days=i)},A,{store},{demand}\n"
        for i in range(35) for store, demand in (("N", 1), ("S", 4))))["version"]
    for store in ("N", "S"):
        assert mapping(client, version, "A", store, "A-" + store).status_code == 201
        scope = {"product": "A", "store": store, "version": version}
        run_id = client.post("/api/models/runs", json=scope).json()["id"]
        assert client.post(f"/api/models/runs/{run_id}/selection", json={"model": "seasonal_naive"}).status_code == 200
    snapshot = client.post(SNAPSHOTS, json={"version": version, "source": "manual", "rows": [
        {"product": "A", "store": "N", "units": 30}, {"product": "A", "store": "S", "units": 0}]}).json()
    assert selection(client, version, snapshot["id"]).status_code == 200
    offers = []
    for i, (cost, lead) in enumerate((("3", 2), ("1", 4))):
        supplier = client.post(SUPPLIERS, json={"code": f"SUP-{i}", "name": f"Supplier {i}"}).json()
        term = client.post(f"{SUPPLIERS}/{supplier['id']}/items", json=quote("A-S", unit_cost=cost,
                           pack_size=2, minimum_order=2, max_order=14, lead_days=lead)).json()
        offers.append({"term_id": term["id"], "quote_revision": term["quote_revision"], "capacity": 14,
                       "verified_on": today.isoformat(), "manual_units": 2 if i == 0 else None})
    purchase = {"version": version, "product": "A", "store": "S", "currency": "USD", "horizon": 7,
                "budget": "30", "quotes": offers}
    modified = {**BASE, "purchase_mode": "multi_supplier", "multi": purchase,
                "transfers": {"product": "A", "confirms_same_each": True, "routes": [
                    {"donor": "N", "recipient": "S", "transit_days": 2, "minimum": 1,
                     "capacity": 8, "transfer_unit_cost": ".5"}]}}
    body = {"version": version, "horizon": 7, "currency": "USD", "baseline": BASE, "modified": modified,
            "selection": {"kind": "product", "product": "A"}, "joint_service_target": .8,
            "holding_cost_per_unit_day": ".1", "shortage_cost_per_unit": "5"}
    response = client.post("/api/scenarios/simulate", json=body)
    assert response.status_code == 200, response.text
    result = response.json()["result"]["joint"]
    assert result["status"] == "optimal" and len(result["strategies"]) == 5
    assert result["metrics"]["service_attained"] and result["orders"][0]["quantity"] == 2
    assert client.get(SNAPSHOTS).json()["active"]["id"] == snapshot["id"]
    assert client.get("/api/purchase-orders").json()["rows"] == []
    missing = client.post("/api/scenarios/simulate", json={**body, "shortage_cost_per_unit": None})
    assert missing.json()["result"]["joint"]["status"] == "insufficient_evidence"


def test_identical_phase_55_strategy_benchmark():
    sites, offers, routes = fixture()
    entities = {("A", store): {"stock": {"units": source.stock, "source_kind": "ledger", "provenance": "observed"},
                "settings": {"safety_stock": source.reserve}, "as_of": source.as_of, "forecast": source.demand,
                "receipts": source.confirmed, "calibration": {}, "selling_price": None,
                "cost": {"cents": None, "source": "unavailable"}, "blocked": None, "warning": None,
                "mapping": True} for store, source in sites.items()}
    transfers = Transfers(product="A", confirms_same_each=True, routes=routes)
    policy = Policy(**BASE).model_copy(update={"purchase_mode": "multi_supplier", "transfers": transfers, "multi": object()})
    request = SimpleNamespace(modified=policy, horizon=4, currency="USD", joint_service_target=.75,
                              demand_pct=0, promotion_lift_pct=0, discount_pct=0,
                              holding_cost_per_unit_day=CARRY, shortage_cost_per_unit=SHORT)
    multi = (("A", "S"), offers, 1200, 100, 0, None)
    result = compare_strategies(entities, request, SimpleNamespace(holding=.1, shortage=4), multi, DAY)
    print([(row["key"], row["status"], row["metrics"], row["runtime_ms"]) for row in result["strategies"]])
    assert result["status"] == "optimal", result
    assert result["metrics"]["total"] == pytest.approx(float(exhaustive(sites, offers, routes[0], Decimal(12), .75)))
    assert [row["key"] for row in result["strategies"]] == ["baseline", "purchase_only", "transfer_only", "sequential", "joint"]
    request.shortage_cost_per_unit = Decimal(0)
    cheaper = compare_strategies(entities, request, SimpleNamespace(holding=.1, shortage=0), multi, DAY)
    sequential = cheaper["strategies"][-2]["metrics"]
    print('zero-penalty tradeoff', sequential, cheaper['metrics'])
    assert cheaper["metrics"]["fill_rate"] >= .75 and cheaper["metrics"]["total"] < sequential["total"]
