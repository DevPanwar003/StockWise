import csv
from io import StringIO

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from stockwise.planning_forecasts import series_id
from stockwise.replenishment_api import PlanRequest
from stockwise.replenishment_scope import ExactScope, matching_plan_keys
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_inventory_snapshots import activate_sales


@pytest.mark.parametrize("identifier", ["A B", "A-B", "A/B", r"A\B", "A:B", "A|B", "A,B",
                                      "(A B)", "会計・東", "00123"])
@pytest.mark.parametrize("kind", ["product", "store"])
def test_literal_identifiers_resolve_as_stored(identifier, kind):
    key = (identifier, "North") if kind == "product" else ("Sample", identifier)
    other = ("X", "Y")
    assert matching_plan_keys([key, other], identifier) == [key]
    assert matching_plan_keys([key, other], "", ExactScope(kind=kind, **{kind: identifier})) == [key]


@pytest.mark.parametrize("separator", [" ", "|", "/", ":", ",", " - "])
def test_literal_and_pair_require_explicit_choice(separator):
    keys = [("A" + separator + "B", "X"), ("A", "B")]
    with pytest.raises(HTTPException) as failure:
        matching_plan_keys(keys, keys[0][0])
    assert failure.value.status_code == 422 and failure.value.detail["code"] == "scope_ambiguous"
    assert [matching_plan_keys(keys, "", ExactScope(**choice)) for choice in failure.value.detail["candidates"]] == [
        [keys[0]], [keys[1]],
    ]


def test_exact_numbers_case_and_unicode_remain_distinct():
    keys = [("00123", "North"), ("123", "North"), ("SKU", "North"), ("sku", "North"), ("ＳＫＵ", "North")]
    for key in keys:
        assert matching_plan_keys(keys, "", ExactScope(kind="pair", product=key[0], store=key[1])) == [key]
    assert matching_plan_keys(keys, "123") == [keys[1]]
    assert matching_plan_keys(keys, "SKU") == [keys[2]]
    with pytest.raises(HTTPException) as failure:
        matching_plan_keys(keys, "Ｓku")
    assert failure.value.detail["candidate_count"] == 3
    assert matching_plan_keys(keys, "", ExactScope(kind="product", product="Sku")) == []
    assert matching_plan_keys(keys, "not found") == []
    assert matching_plan_keys(keys, " ") == keys


def test_exact_pair_uses_tuple_even_when_joined_strings_are_identical():
    left, right = ("A|B", "C"), ("A", "B|C")
    assert "|".join(left) == "|".join(right)
    assert series_id(1, left) != series_id(1, right)
    with pytest.raises(HTTPException):
        matching_plan_keys([left, right], "A|B|C")
    assert matching_plan_keys([left, right], "", ExactScope(kind="pair", product="A", store="B|C")) == [right]
    assert matching_plan_keys([("A", None), right], "", ExactScope(kind="pair", product="A")) == [("A", None)]


@pytest.mark.parametrize("changes", [
    {"selection": {"kind": "store", "store": ""}}, {"selection": {"kind": "pair", "product": 123}},
    {"selection": {"kind": "product", "product": "  "}}, {"selection": {"kind": "store", "store": "A", "product": "B"}},
    {"scope": 123}, {"scope": "A", "selection": {"kind": "product", "product": "A"}},
])
def test_invalid_or_mixed_scope_fails_validation(changes):
    with pytest.raises(ValidationError):
        PlanRequest(version=1, lead_days=1, review_days=2, service_level=.95, **changes)


def test_scope_receipts_commitments_and_budget_bind_exact_uploaded_identifiers(client, monkeypatch):
    dataset = activate_sales(client, "date,sku,store,units,inventory\n"
                             "2025-01-01,A|B,C,1,1\n2025-01-01,A,B|C,1,2\n")
    monkeypatch.setattr("stockwise.replenishment_api.forecast_evidence", lambda *_: ([4, 5, 5], [], None, "Fixture"))
    base = {"version": dataset["version"], "lead_days": 1, "review_days": 2, "service_level": .95, "budget": "8.00"}
    rejected = client.post("/api/replenishment", json={**base, "scope": "A|B|C"})
    assert rejected.status_code == 422 and rejected.json()["detail"]["candidate_count"] == 2
    purchases = []
    for product, store, stock in [("A|B", "C", 1), ("A", "B|C", 2)]:
        inputs = {**base, "selection": {"kind": "pair", "product": product, "store": store},
                  "items": [{"product": product, "store": store, "safety_stock": 0, "unit_cost": "1.00",
                             "order_units": 2} if product == "A|B" else
                            {"product": product, "store": store, "safety_stock": 0, "unit_cost": "1.00"}]}
        response = client.post("/api/replenishment", json=inputs)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["matching_series"] == 1
        row = result["rows"][0]
        assert (row["product"], row["store"], row["stock"]["units"]) == (product, store, stock)
        assert row["planned_units"] == (2 if product == "A|B" else 8)
        purchases.append((inputs, result["evidence"]))
    (old, receipt), (new, new_receipt) = purchases
    assert receipt["id"] != new_receipt["id"]
    tampered = client.post("/api/replenishment/export", json={"inputs": new, "evidence": receipt})
    assert tampered.status_code == 409 and tampered.json()["detail"]["code"] == "inputs_changed"
    imported = client.post("/api/replenishment", json={**new, "items": old["items"]})
    assert imported.status_code == 422
    exported = client.post("/api/replenishment/export", json={"inputs": new, "evidence": new_receipt})
    assert exported.status_code == 200, exported.text
    row = next(csv.DictReader(StringIO(exported.text)))
    assert (row["scope_mode"], row["scope_product"], row["scope_store"], row["order_units"]) == ("pair", "A", "B|C", "8")
