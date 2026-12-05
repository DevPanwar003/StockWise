from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from stockwise.db import DatasetVersion, database_engine, utc_now
from stockwise.purchase_models import PurchaseOrder, PurchasingEvent
from stockwise.supplier_models import Supplier
from tests.isolation import BACKEND, PREFIX, isolated_settings
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_inventory_snapshots import activate_sales
from tests.test_replenishment_export import calculate, export, trained  # noqa: F401

API = "/api/suppliers"


@pytest.mark.parametrize(("before", "after", "added"), [
    ("0006_inventory_snapshots", "0007_supplier_management",
     {"stock_items", "dataset_stock_mappings", "suppliers", "supplier_items"}),
    ("0007_supplier_management", "0008_purchase_orders",
     {"purchase_orders", "purchase_order_lines", "purchasing_events"}),
    ("0008_purchase_orders", "0009_goods_receipts",
     {"goods_receipts", "goods_receipt_lines", "inventory_movements"}),
    ("0009_goods_receipts", "0010_purchase_invoices",
     {"purchase_invoices", "purchase_invoice_lines", "invoice_receipt_allocations"}),
    ("0010_purchase_invoices", "0011_inventory_ledger",
     {"inventory_ledger_accounts", "inventory_reconciliations"}),
    ("0011_inventory_ledger", "0012_alerts", {"alerts", "alert_events"}),
    ("0012_alerts", "0013_monitoring", {"monitoring_schedule", "monitoring_runs"}),
    ("0013_monitoring", "0014_decisions", {"decisions", "decision_events"}),
    ("0014_decisions", "0015_business_reports", {"report_snapshots"}),
    ("0015_business_reports", "0016_decision_outcomes", {"decision_outcome_links"}),
    ("0016_decision_outcomes", "0017_application_sessions", {"application_sessions"}),
    ("0017_application_sessions", "0018_tenant_isolation", {"tenants", "tenant_memberships", "workspace_identity"}),
    ("0018_tenant_isolation", "0019_workspace_rbac", {"workspace_access_audit"}),
    ("0019_workspace_rbac", "0020_business_onboarding", {"tenant_businesses", "tenant_invitations"}),
])
def test_additive_upgrade_preserves_legacy_tables_and_data(before, after, added):
    with TemporaryDirectory(prefix=PREFIX) as temp:
        target = isolated_settings(Path(temp))
        engine = database_engine(target.database_url)
        config = Config(str(BACKEND / "alembic.ini"))
        config.set_main_option("script_location", str(BACKEND / "migrations").replace("%", "%%"))
        try:
            with engine.begin() as connection:
                config.attributes["connection"] = connection
                command.upgrade(config, before)
                legacy = set(inspect(connection).get_table_names())
                connection.execute(text("INSERT INTO workspace_dataset (id, active_version) VALUES (91, NULL)"))
                if before in ("0008_purchase_orders", "0009_goods_receipts"):
                    connection.execute(DatasetVersion.__table__.insert().values(
                        version=1, id="legacy-dataset", filename="synthetic.csv", bytes=10, sha256="0" * 64,
                        uploaded_at=utc_now(), preview={}))
                    connection.execute(Supplier.__table__.insert().values(id="legacy-supplier", code="0002", name="Synthetic"))
                    connection.execute(PurchaseOrder.__table__.insert().values(
                        id="legacy-order", order_number="OLD-01", supplier_id="legacy-supplier",
                        supplier_snapshot={"name": "Synthetic"}, dataset_version=1,
                        currency="USD", status="issued", revision=2))
                    connection.execute(PurchasingEvent.__table__.insert().values(
                        id="legacy-event", order_id="legacy-order", kind="issued", request_key="legacy-request",
                        request_hash="0" * 64, response={"status": "issued"}))
            with engine.begin() as connection:
                config.attributes["connection"] = connection
                command.upgrade(config, after)
                assert set(inspect(connection).get_table_names()) - legacy == added
                assert connection.execute(text("SELECT id FROM workspace_dataset WHERE id=91")).scalar_one() == 91
                assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == after
                if before in ("0008_purchase_orders", "0009_goods_receipts"):
                    assert connection.execute(text("SELECT kind FROM purchasing_events")).scalar_one() == "issued"
        finally:
            engine.dispose()


def create_supplier(client):
    response = client.post(API, json={"code": "0001", "name": "Acme"})
    assert response.status_code == 201, response.text
    return response.json()


def mapping(client, version, product, store, stock_code, create=True):
    return client.post(API + "/mappings", json={"version": version, "product": product, "store": store,
                       "stock_code": stock_code, "create_stock_item": create})


def quote(stock_code, **changes):
    return {"stock_code": stock_code, "supplier_sku": "0007", "unit": "each", "currency": "USD",
            "unit_cost": "2.15", "pack_size": 5, "minimum_order": 5, "max_order": 100,
            "lead_days": 8, **changes}


def lookup(client, version, product, store=None):
    return client.get(API + "/terms", params={"version": version, "product": product,
                                             **({"store": store} if store is not None else {})})


def test_crud_and_exact_lookups_preserve_storeless_identity(client):
    version = activate_sales(client, "date,sku,units\n2025-01-01,0001,4\n2025-01-01,0010,9\n")["version"]
    supplier = create_supplier(client)
    assert client.post(API, json={"code": "0001", "name": "Duplicate"}).status_code == 409
    assert mapping(client, version, "0001", None, "SKU-A").status_code == 201
    assert mapping(client, version, "0010", None, "SKU-A", False).status_code == 409
    assert mapping(client, version, "0010", None, "SKU-A").status_code == 409
    assert mapping(client, version, "0001", "N", "SKU-B").status_code == 404
    path = API + "/" + supplier["id"]
    response = client.post(path + "/items", json=quote("SKU-A"))
    assert response.status_code == 201, response.text
    item = response.json()
    assert item["supplier_sku"] == "0007" and item["unit_cost"] == "2.15"
    assert lookup(client, version, "0001").json()["rows"][0]["id"] == item["id"]
    assert lookup(client, version, "1").json()["rows"] == []
    assert client.post(path + "/items", json=quote("SKU-A")).status_code == 409
    assert client.put(path + "/items/" + item["id"], json=quote("SKU-A", archived=True)).status_code == 200
    assert lookup(client, version, "0001").json()["rows"] == []
    assert client.put(path + "/items/" + item["id"], json=quote("SKU-A", unit_cost="0.00")).status_code == 200
    assert lookup(client, version, "0001").json()["rows"][0]["unit_cost"] == "0.00"
    assert client.put(path, json={"code": "0001", "name": "Acme Updated", "archived": True}).status_code == 200
    assert lookup(client, version, "0001").json()["rows"] == []
    assert client.get(path + "/items").json()["rows"][0]["id"] == item["id"]
    assert client.put(path, json={"code": "0001", "name": "Acme Updated"}).status_code == 200
    assert lookup(client, version, "0001").json()["rows"][0]["supplier_name"] == "Acme Updated"
    version2 = activate_sales(client, "date,sku,units\n2025-01-02,0001,5\n")["version"]
    assert lookup(client, version2, "0001").json()["rows"] == []
    assert mapping(client, version2, "0001", None, "SKU-A", False).status_code == 201
    assert lookup(client, version2, "0001").json()["rows"][0]["id"] == item["id"]


def test_terms_validation_and_existing_purchase_receipt(client, trained):
    body, _, _ = trained
    supplier = create_supplier(client)
    assert mapping(client, body["version"], "A", "n", "A-N").status_code == 404
    assert mapping(client, body["version"], "A", "N", "A-N").status_code == 201
    path = API + "/" + supplier["id"] + "/items"
    for value in (True, "NaN", "0.125", 100001):
        assert client.post(path, json=quote("A-N", unit_cost=value)).status_code == 422
    for patch in ({"pack_size": True}, {"pack_size": 1.5}, {"lead_days": 366}, {"currency": "US1"},
                  {"minimum_order": 11, "pack_size": 5, "max_order": 12}):
        assert client.post(path, json=quote("A-N", **patch)).status_code == 422
    before = calculate(client, body)
    item = client.post(path, json=quote("A-N")).json()
    assert lookup(client, body["version"], "A", "N").json()["rows"][0]["id"] == item["id"]
    assert lookup(client, body["version"], "A", "n").json()["rows"] == []
    assert client.put(path + "/" + item["id"], json=quote("A-N", unit_cost="14.25")).status_code == 200
    assert calculate(client, body)["evidence"]["id"] == before["evidence"]["id"]
    assert export(client, body, before).status_code == 200


def test_supplier_records_are_hidden_in_read_only_mode(settings):
    from dataclasses import replace

    from tests.isolation import LoopbackClient as TestClient
    from tests.isolation import create_app

    with TestClient(create_app(replace(settings, read_only=True))) as app:
        assert app.get(API).status_code == 403
        assert app.get(API + "/terms", params={"version": 1, "product": "A"}).status_code == 403
        assert app.post(API, json={"code": "X", "name": "Private"}).status_code == 403
