from dataclasses import replace
from datetime import timedelta
from itertools import product
from types import SimpleNamespace

import pytest

from stockwise import multi_supplier_allocation as optimization
from stockwise.db import utc_now
from tests.test_goods_receipts import draft, payload, post
from tests.test_inventory_ledger import certify, issue, opening  # noqa: F401
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_inventory_snapshots import API as SNAPSHOTS, activate_sales, selection
from tests.test_purchase_orders import setup
from tests.test_replenishment_export import calculate, export
from tests.test_supplier_management import API as SUPPLIERS, quote


def brute(stock, demand, inbound, offers, budget, reserve):
    baseline = optimization.replay(stock, demand, inbound, offers, [x.manual or 0 for x in offers])
    cap = max(reserve, baseline[-1].ending)
    candidates = []
    for packs in product(*(range(x.maximum_packs + 1) for x in offers)):
        units = [n * x.pack for n, x in zip(packs, offers)]
        spend = sum(n * x.unit_price for n, x in zip(units, offers))
        if spend > budget or not all(x.permits(n) for x, n in zip(offers, units)):
            continue
        timeline = optimization.replay(stock, demand, inbound, offers, units)
        if timeline[-1].ending <= cap:
            candidates.append((optimization.outcome(timeline), spend, sum(units)))
    return min(candidates)


def test_multi_supplier_matches_exhaustive_and_single_supplier_benchmark():
    demand = [4] * 4
    fast = optimization.Offer("fast", 2, 2, 4, 400, 1)
    slow = optimization.Offer("slow", 2, 1, 4, 200, 3)
    both = [fast, slow]
    single = []
    for offer in both:
        quantities, status = optimization.allocate_suppliers(0, demand, {}, [offer], 4800)
        assert status == "optimal"
        timeline = optimization.replay(0, demand, {}, [offer], quantities)
        measured = (optimization.outcome(timeline), offer.unit_price * quantities[0], quantities[0])
        assert measured == brute(0, demand, {}, [offer], 4800, 0)
        single.append(measured)
    split, status = optimization.allocate_suppliers(0, demand, {}, both, 4800)
    assert status == "optimal" and split == [8, 8]
    assert min(single) == (8, 1600, 8)
    assert brute(0, demand, {}, both, 4800, 0) == (0, 4800, 16)
    for budget in (0, 1200, 2400, 3200, 4200):
        quantities, status = optimization.allocate_suppliers(1, demand, {3: 2}, both, budget, 1)
        assert status == "optimal"
        timeline = optimization.replay(1, demand, {3: 2}, both, quantities)
        assert (optimization.outcome(timeline), sum(x.unit_price * n for x, n in zip(both, quantities)),
                sum(quantities)) == brute(1, demand, {3: 2}, both, budget, 1)
    manual = [replace(fast, manual=4), slow]
    assert optimization.allocate_suppliers(0, demand, {}, manual, 3200) == ([4, 8], "optimal")
    assert optimization.allocate_suppliers(0, demand, {}, manual, 1500) == (None, "manual_infeasible")
    assert optimization.allocate_suppliers(0, demand, {}, [replace(fast, manual=2)], 4000) == (None, "manual_infeasible")
    assert optimization.allocate_suppliers(0, demand, {}, [replace(fast, manual=3)], 4000) == (None, "manual_infeasible")
    assert optimization.allocate_suppliers(0, demand, {}, [replace(fast, manual=10)], 4000) == (None, "manual_infeasible")


def test_timeout_and_infeasible_results_are_not_called_optimal(monkeypatch):
    offer = optimization.Offer("sup", 2, 1, 4, 200, 1)
    original = optimization.solve_milp

    def limited(*args):
        solve = original(*args)
        return SimpleNamespace(status=1, x=solve.x)

    monkeypatch.setattr(optimization, "solve_milp", limited)
    assert optimization.allocate_suppliers(0, [2, 2], {}, [offer], 800) == ([4], "feasible_timeout")
    monkeypatch.setattr(optimization, "solve_milp", lambda *args: SimpleNamespace(status=1, x=None))
    assert optimization.allocate_suppliers(0, [2, 2], {}, [offer], 800) == (None, "timeout")
    monkeypatch.setattr(optimization, "solve_milp", lambda *args: SimpleNamespace(status=2, x=None))
    assert optimization.allocate_suppliers(0, [2, 2], {}, [offer], 800) == (None, "infeasible")
    monkeypatch.setattr(optimization, "solve_milp", lambda *args: SimpleNamespace(status=0, x=[2.2, 1, 2, 2]))
    assert optimization.allocate_suppliers(0, [2, 2], {}, [offer], 800) == (None, "not_verified")


def test_issued_receipts_are_counted_once_in_ledger_mode(client, opening):
    scope, today, supplier, term = opening
    run = client.post("/api/models/runs", json=scope).json()["id"]
    assert client.post(f"/api/models/runs/{run}/selection", json={"model": "seasonal_naive"}).status_code == 200
    url, order = issue(client, scope, supplier, term, "MULTI-INBOUND", today + timedelta(days=2))
    body = {**scope, "currency": "USD", "horizon": 7, "budget": "0", "quotes": [
        {"term_id": term["id"], "quote_revision": term["quote_revision"], "verified_on": today.isoformat(),
         "capacity": 20, "arrival_date": (today + timedelta(days=2)).isoformat(), "manual_units": 0}]}
    path = "/api/multi-supplier"
    blocked = client.post(path, json=body).json()
    assert blocked["status"] == "unavailable" and "Snapshot inbound" in blocked["reason"]
    assert certify(client, scope, today, 20).status_code == 200
    planned = client.post(path, json=body).json()
    assert planned["status"] == "optimal" and planned["confirmed_inbound"] == 20
    assert planned["open_purchase_order_lines"] == 1
    receipt = draft(client, url, payload(order, "DEL-MULTI", 8))
    assert post(client, url, receipt).status_code == 200
    assert client.post(path, json=body).json()["status"] == "unavailable"
    assert certify(client, scope, today, 28).status_code == 200
    refreshed = client.post(path, json=body).json()
    assert refreshed["confirmed_inbound"] == 12 and refreshed["rows"] == []
    assert refreshed["baseline_shortage"] == planned["baseline_shortage"]


def test_exact_scope_fresh_quotes_manual_preservation_and_no_conversion(client):
    today = utc_now().date()
    first = today - timedelta(days=34)
    version = activate_sales(client, "date,sku,store,units\n" + "".join(
        f"{first + timedelta(days=i)},A,N,4\n" for i in range(35)))["version"]
    scope = {"version": version, "product": "A", "store": "N"}
    run = client.post("/api/models/runs", json=scope).json()["id"]
    assert client.post(f"/api/models/runs/{run}/selection", json={"model": "seasonal_naive"}).status_code == 200
    _, term = setup(client, version, pack_size=2, minimum_order=2, max_order=20, lead_days=1)
    seller = client.post(SUPPLIERS, json={"code": "0002", "name": "Budget Supplier"}).json()
    saved = client.post(f"{SUPPLIERS}/{seller['id']}/items",
                        json=quote("A-N", unit_cost="1.00", pack_size=2, lead_days=4)).json()
    snapshot = client.post(SNAPSHOTS, json={"version": version, "source": "manual",
                        "rows": [{"product": "A", "store": "N", "units": 0}]}).json()
    assert selection(client, version, snapshot["id"]).status_code == 200
    request = {"version": version, "lead_days": 3, "review_days": 4, "service_level": .95,
               "items": [{"product": "A", "store": "N", "safety_stock": 0, "unit_cost": "2.00"}]}
    original = calculate(client, request)
    inputs = {**scope, "horizon": 7, "currency": "USD", "budget": "40",
              "quotes": [{"term_id": row["id"], "quote_revision": row["quote_revision"],
                          "verified_on": today.isoformat(), "capacity": 20} for row in (term, saved)]}
    inputs["quotes"][0]["manual_units"] = 12
    path = "/api/multi-supplier"
    response = client.post(path, json=inputs)
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["status"] == "optimal", report
    assert report["projected_shortage"] == 0 and report["remaining_budget"] == "0.00"
    assert [(row["quantity"], row["manual"]) for row in report["rows"]] == [(12, True), (16, False)]
    assert report["offers"][0]["otif"] is None
    assert client.post(path, json={**inputs, "minimum_otif": 0.8}).json()["status"] == "manual_infeasible"
    assert client.post(path, json={**inputs, "store": "n"}).json()["status"] == "unavailable"
    assert client.post(path, json={**inputs, "currency": "EUR"}).json()["status"] == "manual_infeasible"
    assert client.post(path, json={**inputs, "quotes": inputs["quotes"] * 2}).status_code == 422
    stale = {**inputs, "quotes": [{**inputs["quotes"][0], "verified_on": (today - timedelta(days=31)).isoformat()}]}
    assert client.post(path, json=stale).json()["status"] == "manual_infeasible"
    changed = client.put(f"{SUPPLIERS}/{seller['id']}/items/{saved['id']}",
                         json=quote("A-N", unit_cost="1.50", pack_size=2, lead_days=4))
    assert changed.status_code == 200, changed.text
    revised = client.post(path, json=inputs).json()
    assert revised["offers"][1]["status"] == "ineligible"
    assert client.post("/api/replenishment/convert", json=report).status_code == 422
    assert calculate(client, request)["evidence"]["id"] == original["evidence"]["id"]
    assert export(client, request, original).status_code == 200
