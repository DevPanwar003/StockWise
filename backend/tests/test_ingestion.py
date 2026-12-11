import hashlib
import json

import pytest
from tests.isolation import LoopbackClient as TestClient

from tests.isolation import PREFIX, create_app, migrate_test_database
from tempfile import TemporaryDirectory
from pathlib import Path

MAPPING = {
    "date": "day", "product_id": "sku", "units_sold": "qty", "store_id": "store",
    "price": "price", "promotion": "promo", "inventory": "stock", "category": "category",
}
CSV = (
    "day,sku,qty,store,price,promo,stock,category\n"
    "2025-01-01,SKU1,10,A,3,yes,20,Pantry\n"
    "2025-01-01,SKU1,10,A,3,yes,20,Pantry\n"
    "2025-01-03,sku1,10,a,3,no,20,Pantry\n"
    "2025-01-03,SKU1,10,A,3,no,20,Pantry\n"
    "2025-01-03,SKU1,10,A,3,no,21,Pantry\n"
    "2025-01-03,SKU2,10,A,3,no,20,Pantry\n"
    "2025-01-03,SKU2,10,A,3,no,21,Pantry\n"
    "2025-01-03,SKU2,1000,A,3,no,20,Pantry\n"
    "invalid, SKU1 ,-2,A,-1,unknown,-2,\n"
    "2025-01-03,,oops,A,NY,,20,Pantry\n"
).encode()
HEADERS = {"Content-Type": "text/csv", "X-Filename": "sales.csv"}


@pytest.fixture
def settings():
    with TemporaryDirectory(prefix=PREFIX) as root:
        yield migrate_test_database(Path(root), max_bytes=1000)


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as client:
        yield client


def upload(client, body=CSV, headers=HEADERS):
    response = client.post("/api/datasets", content=body, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def validate(client, dataset, mapping=MAPPING):
    response = client.post(f"/api/datasets/{dataset['id']}/validate", json={"mapping": mapping})
    assert response.status_code == 200, response.text
    return response.json()


def activate(client, dataset, acknowledge=True):
    return client.post(f"/api/datasets/{dataset['id']}/activate", json={
        "report_id": dataset["report_id"], "acknowledge_issues": acknowledge,
    })


def test_profile_counts_and_persists_separate_data(client, settings):
    draft = upload(client, headers={**HEADERS, "X-Filename": "..%2F..%5Csales.csv"})
    assert draft["filename"] == "sales.csv"
    assert draft["status"] == "draft"
    assert draft["sha256"] == hashlib.sha256(CSV).hexdigest()
    assert len(draft["preview"]["rows"]) == 8
    assert draft["preview"]["suggested_mapping"] == MAPPING
    assert (settings.storage / "raw" / f"{draft['id']}.csv").read_bytes() == CSV
    download = client.get(f"/api/datasets/{draft['id']}/original")
    assert download.content == CSV and download.headers["content-disposition"].startswith("attachment;")
    reviewed = validate(client, draft)
    report = reviewed["report"]
    assert (report["row_count"], report["column_count"], report["usable_rows"]) == (10, 8, 8)
    assert (report["date_min"], report["date_max"]) == ("2025-01-01", "2025-01-03")
    assert (report["products"], report["stores"], report["duplicates"], report["gap_days"]) == (4, 2, 1, 1)
    issues = {(item["code"], item["column"]): item for item in report["issues"]}
    for key in [
        ("invalid_date", "day"), ("negative_sales", "qty"), ("non_numeric", "qty"),
        ("identifier_variant", "sku"), ("identifier_variant", "store"), ("date_gap", "day"),
        ("outlier", "qty"), ("missing", "category"), ("duplicate", None), ("invalid_promotion", "promo"),
    ]:
        assert key in issues
    assert issues[("invalid_price", "price")]["count"] == 2
    assert issues[("negative_sales", "qty")]["examples"][0]["record"] == 10
    distributions = {item["column"]: item for item in report["distributions"]}
    assert sum(bin["count"] for bin in distributions["qty"]["values"]) == 8
    assert distributions["day"]["values"] == [{"label": "2025-01", "count": 9}]
    path = settings.storage / "processed" / f"{reviewed['report_id']}.jsonl"
    normalized = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert len(normalized) == 10
    assert normalized[8]["units_sold"] is None
    assert normalized[8]["product_id"] == " SKU1 "
    assert normalized[7]["units_sold"] == 1000
    assert normalized[0]["promotion"] is True
    assert normalized[0] | {"record": 3} == normalized[1]


def test_activation_confirmation_versions_and_restart(client, settings):
    first = validate(client, upload(client))
    assert activate(client, first, acknowledge=False).status_code == 422
    result = activate(client, first)
    assert result.status_code == 200, result.text
    assert result.json()["is_active"] is True and result.json()["status"] == "confirmed"
    assert client.post(f"/api/datasets/{first['id']}/validate", json={"mapping": MAPPING}).status_code == 409
    second_draft = upload(client, CSV.replace(b"Pantry", b"Dry goods"))
    second = validate(client, second_draft)
    second_revised = validate(client, second_draft)
    assert activate(client, second).status_code == 409
    assert activate(client, second_revised).status_code == 200
    with TestClient(create_app(settings)) as restarted:
        catalog = restarted.get("/api/datasets?limit=1").json()
        assert catalog["active"]["version"] == 2
        assert catalog["next_offset"] == 1
        prior = restarted.get("/api/datasets?offset=1&limit=1").json()["versions"][0]
        assert prior["version"] == 1 and prior["is_active"] is False
        assert prior["status"] == "confirmed"


@pytest.mark.parametrize(("content", "message"), [
    (b"", "empty"),
    (b"day,sku,qty", "no data"),
    (b"day,sku,sku\na,b,c\n", "unique"),
    (b"day,sku,qty\na,b\n", "Expected 3"),
    (b"day,sku,qty\n\xff,b,2\n", "UTF-8"),
    (b'day,sku,qty\n"broken,b,2\n', "malformed"),
])
def test_bad_upload_cleans_staged_file(client, settings, content, message):
    response = client.post("/api/datasets", content=content, headers=HEADERS)
    assert response.status_code == 422
    assert message in response.json()["detail"]
    assert not list((settings.storage / "raw").iterdir())
    assert client.get("/api/datasets").json()["versions"] == []


def test_size_checked_with_and_without_content_length(client, settings):
    assert client.post("/api/datasets", content=b"x" * 1001, headers=HEADERS).status_code == 413
    chunks = iter([b"x" * 600, b"y" * 401])
    assert client.post("/api/datasets", content=chunks, headers=HEADERS).status_code == 413
    assert not list((settings.storage / "raw").iterdir())


def test_no_valid_required_records_cannot_activate(client):
    draft = upload(client, b"day,sku,qty\ninvalid,A,1\n2025-03-01,B,NaN\n")
    path = f"/api/datasets/{draft['id']}/validate"
    assert client.post(path, json={"mapping": {"date": "day"}}).status_code == 422
    assert client.post(path, json={"mapping": {"date": "day", "product_id": "day", "units_sold": "qty"}}).status_code == 422
    reviewed = validate(client, draft, {key: MAPPING[key] for key in ("date", "product_id", "units_sold")})
    assert reviewed["report"]["usable_rows"] == 0
    assert activate(client, reviewed).status_code == 422


def test_full_csv_validation_reports_errors_after_preview(client):
    lines = ["day,sku,qty"] + ["2025-03-01,A,1"] * 10 + ["malformed,record"]
    draft = upload(client, "\n".join(lines).encode())
    response = client.post(f"/api/datasets/{draft['id']}/validate", json={
        "mapping": {"date": "day", "product_id": "sku", "units_sold": "qty"},
    })
    assert response.status_code == 422
    assert "record 12" in response.json()["detail"]
    assert client.get(f"/api/datasets/{draft['id']}").json()["status"] == "draft"


def test_repeated_import_resumes_existing_version_without_activation(client, settings):
    draft = upload(client)
    repeated = client.post("/api/datasets", content=CSV, headers={**HEADERS, "X-Filename": "copy.csv"})
    assert repeated.status_code == 200
    assert repeated.json()["id"] == draft["id"] and repeated.json()["reused"]
    assert client.get("/api/datasets").json()["active"] is None
    assert activate(client, validate(client, draft)).status_code == 200
    assert client.post("/api/datasets", content=CSV, headers=HEADERS).json()["is_active"]
    assert len(list((settings.storage / "raw").iterdir())) == 1
    remap = client.post(f"/api/datasets/{draft['id']}/remap")
    assert remap.status_code == 201 and remap.json()["id"] != draft["id"]
