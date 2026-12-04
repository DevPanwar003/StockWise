from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_purchase_orders import setup
from tests.test_replenishment_export import assert_stale, calculate, export, trained  # noqa: F401
from tests.test_supplier_management import API as SUPPLIERS, quote


def test_saved_fields_bind_quote_revision_and_keep_manual_plans_independent(client, trained):
    manual, _, _ = trained
    _, term = setup(client, manual["version"], lead_days=7)
    reference = {"term_id": term["id"], "quote_revision": term["quote_revision"]}
    copied = {**manual, "lead_quote": {**reference, "product": "A", "store": "N"},
              "items": [{**manual["items"][0], "quote_sources": {"pack_size": reference, "unit_cost": reference}}]}
    independent = calculate(client, manual)
    bound = calculate(client, copied)
    assert export(client, copied, bound).status_code == 200
    assert copied["items"][0]["quote_sources"] == bound["rows"][0]["quote_sources"]
    bad = {**copied, "items": [{**copied["items"][0], "unit_cost": "3.00"}]}
    assert_stale(export(client, bad, bound), "inputs_changed")
    edited = client.put(f"{SUPPLIERS}/{term['supplier_id']}/items/{term['id']}",
                        json=quote("A-N", unit_cost="2.25", pack_size=10, lead_days=7))
    assert edited.status_code == 200, edited.text
    assert_stale(export(client, copied, bound), "supplier_changed")
    assert export(client, manual, independent).status_code == 200


def test_scope_swap_and_advisory_route_injection_are_blocked(client, trained):
    manual, _, _ = trained
    _, term = setup(client, manual["version"], lead_days=7)
    lead = {"term_id": term["id"], "quote_revision": term["quote_revision"], "product": "A", "store": "n"}
    assert client.post("/api/replenishment", json={**manual, "lead_quote": lead}).status_code == 422
    plan = calculate(client, manual)
    injected = {**manual, "routes": [{"donor": "N", "recipient": "S", "quantity": 1}]}
    assert export(client, injected, plan).status_code == 422
    tampered = {**plan, "evidence": {**plan["evidence"], "components": {**plan["evidence"]["components"],
                                                                     "inventory": "0" * 64}}}
    assert_stale(export(client, manual, tampered), "unverifiable")
