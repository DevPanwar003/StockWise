import pytest

from stockwise.statistical import paired_test
from tests.test_ingestion import activate, client, settings, upload, validate  # noqa: F401

LAB = "/api/analytics/statistical"


def test_exact_sign_test_and_ties():
    outcome = paired_test([2] * 8 + [0, 0])
    assert outcome["test"] == "Exact paired sign test"
    assert outcome["n"] == 10 and outcome["informative"] == 8
    assert outcome["statistic"] == 8 and outcome["p"] == pytest.approx(2 / 256)
    assert outcome["effect"] == 1 and outcome["interval"] == pytest.approx([.630583, 1], abs=1e-6)
    assert paired_test([0] * 50)["test"] is None
    assert paired_test([5] * 7)["p"] is None


def test_paired_t_test_known_statistic_and_effect():
    outcome = paired_test(list(range(-9, 21)))
    assert outcome["test"] == "Paired t-test"
    assert outcome["mean"] == pytest.approx(5.5)
    assert outcome["statistic"] == pytest.approx(5.5 / (77.5 / 30)**.5)
    assert outcome["effect"] == pytest.approx(5.5 / 77.5**.5)
    assert outcome["interval"][0] > 0
    assert 0 < outcome["p"] < .05


def test_skewed_differences_use_sign_test():
    assert paired_test([1] * 29 + [1000])["test"] == "Exact paired sign test"


def test_active_upload_reproducibility_and_optional_fields(client):
    assert client.post(LAB, json={}).json() == {"dataset": None, "sections": []}
    csv = ("date,sku,units,store,category,price,promo\n"
           "2025-01-03,A,2,N,Food,4,no\n"
           "2025-01-04,A,8,N,Food,2,yes\n"
           "2025-01-05,A,9,N,Food,1,yes\n"
           "2025-01-05,A,1,N,Food,1,no\n"
           "2025-01-05,B,4,N,Drink,,\n").encode()
    draft = upload(client, csv)
    reviewed = validate(client, draft, draft["preview"]["suggested_mapping"])
    assert client.post(LAB, json={}).json()["dataset"] is None
    assert activate(client, reviewed).status_code == 200
    response = client.post(LAB, json={})
    assert response.status_code == 200, response.text
    assert response.json() == client.post(LAB, json={}).json()
    assert response.headers["cache-control"] == "no-store"
    sections = {item["key"]: item for item in response.json()["sections"]}
    assert len(sections) == 7
    assert sections["promotion"]["inference"]["mean"] == 6
    assert "1 mixed-status and 1 incomplete-status" in sections["promotion"]["data"]
    assert sections["weekdays"]["inference"]["mean"] == 9
    assert sections["price"]["metrics"][1]["value"] == pytest.approx(-1)
    assert sections["seasonality"]["table"]["rows"][0] == [1, 1, 8]
    assert client.post(LAB, json={"category": "absent"}).json()["sections"] == []
    no_optional = upload(client, b"date,sku,units\n2025-01-01,A,1\n")
    assert activate(client, validate(client, no_optional, no_optional["preview"]["suggested_mapping"])).status_code == 200
    sections = {item["key"]: item for item in client.post(LAB, json={}).json()["sections"]}
    assert sections["price"]["metrics"][1]["value"] is None
    assert sections["categories"]["table"] is None


