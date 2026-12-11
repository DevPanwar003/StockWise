from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, timedelta
import os
from pathlib import Path
import secrets
from subprocess import run as command
import tarfile
from statistics import median, quantiles
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from stockwise.db import database_engine
from stockwise.gateway_config import Gateway
from stockwise.monitoring import LEASE, claim
from stockwise.reporting import tick_report
from stockwise.db import utc_now
from stockwise.recovery import backup, health, prune, restore
from stockwise.recovery_bundle import MARKER, verify
from stockwise.tenant_models import LEGACY_TENANT
from tests.isolation import PREFIX, create_app
from tests.test_ingestion import activate, upload, validate
from tests.test_inventory_ledger import API as LEDGER, certify, issue, move, opening
from tests.test_purchase_invoices import create
from tests.test_replenishment_export import assert_stale, calculate, export
from tests.test_sessions import ORIGIN, assertion, enroll, login
from tests.test_tenants import OTHER, postgres_workspace


def memory_mib():
    if os.name != "nt":
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
            (field, ctypes.c_size_t) for field in
            ("peak", "current", "peak_pool", "pool", "peak_nonpaged", "nonpaged", "pagefile", "peak_pagefile")
        ]

    data = Counters()
    data.size = ctypes.sizeof(data)
    current = ctypes.windll.kernel32.GetCurrentProcess
    current.restype = wintypes.HANDLE
    memory = ctypes.windll.psapi.GetProcessMemoryInfo
    memory.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    if not memory(current(), ctypes.byref(data), data.size):
        raise OSError("Process memory measurement failed.")
    return data.peak / 1024**2


def measure(client, path, *, body=None, concurrency=1):
    def call(_):
        started = perf_counter()
        response = client.get(path) if body is None else client.post(path, json=body)
        assert response.status_code == 200, response.text
        return (perf_counter() - started) * 1000

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        results = list(pool.map(call, range(24)))
    return round(median(results), 2), round(quantiles(results, n=20, method="inclusive")[18], 2)


def test_postgres_backup_restore_and_benchmark(monkeypatch):
    names = ("SOURCE", "TARGET", "FAILURE")
    urls = [(os.getenv(f"STOCKWISE_RECOVERY_{n}_OWNER"), os.getenv(f"STOCKWISE_RECOVERY_{n}_RUNTIME")) for n in names]
    if not all(owner and runtime for owner, runtime in urls):
        pytest.skip("Requires three uniquely named disposable PostgreSQL databases.")
    with TemporaryDirectory(prefix=PREFIX) as temporary:
        root = Path(temporary)
        settings = []
        gateway = Gateway("fixture", "recovery", ORIGIN, secrets.token_bytes(32))
        for name, (owner, runtime) in zip(names, urls, strict=True):
            with TemporaryDirectory(prefix=PREFIX) as isolated:
                item = postgres_workspace(Path(isolated), owner, runtime, LEGACY_TENANT, monkeypatch)
            settings.append(replace(item, storage=root / name.lower(), gateway=gateway))
        source, target, failed = settings
        owner, target_owner, failure_owner = (pair[0] for pair in urls)
        exercise(source, target, failed, owner, target_owner, failure_owner, gateway, root, monkeypatch)


def exercise(source, target, failed, owner, target_owner, failure_owner, gateway, root, monkeypatch):
    monkeypatch.setenv("STOCKWISE_OPERATIONS_SUBJECT", "recovery-owner")
    from stockwise import recovery
    create_app(source, secure=True)
    from stockwise import api

    async def idle(stop, *args, **kwargs):
        await stop.wait()

    monkeypatch.setattr(api, "monitor_until_stopped", idle)
    src_engine = database_engine(owner)
    pending = str(uuid4())
    key = secrets.token_bytes(32)
    store = root / "backups"
    store.mkdir(mode=0o700)
    enroll(replace(source, database_url=owner), gateway, "recovery-owner")
    enroll(replace(source, database_url=owner), gateway, "outside", OTHER)
    with TestClient(create_app(source, secure=True), base_url=ORIGIN, headers={"Origin": ORIGIN}) as writer:
        assert login(writer, assertion(gateway, sub="recovery-owner")).status_code == 200
        assert writer.put("/api/subscription", json={"expected_revision": 0, "plan": "enterprise",
                          "state": "active", "valid_until": "2099-01-01"}).status_code == 200
        bill = writer.post("/api/subscription/billing", json={"reference": "SYNTHETIC-RECOVERY", "amount": "12.50",
            "currency": "INR", "period_start": "2026-01-01", "period_end": "2026-01-31"})
        assert bill.status_code == 201, bill.text
        start = date(2024, 1, 1)
        days = [start + timedelta(days=i) for i in range(250)]
        csv = ("date,sku,store,units\n" + "".join(
            f"{day},P{product},S{location},{5 + day.day % 7}\n"
            for day in days for product in range(40) for location in range(10)
        )).encode()
        started = perf_counter()
        draft = upload(writer, csv)
        checked = validate(writer, draft, draft["preview"]["suggested_mapping"])
        assert activate(writer, checked).status_code == 200
        print(f"BENCHMARK rows=100000 import_seconds={perf_counter()-started:.3f}")
        cold = perf_counter()
        assert writer.post("/api/analytics/demand", json={}).status_code == 200
        print(f"BENCHMARK demand cold_ms={(perf_counter()-cold)*1000:.2f}")
        for concurrent in (1, 4):
            print(f"BENCHMARK demand concurrency={concurrent} p50_p95_ms={measure(writer, '/api/analytics/demand', body={}, concurrency=concurrent)}")
        print(f"BENCHMARK datasets concurrency=8 p50_p95_ms={measure(writer, '/api/datasets', concurrency=8)} peak_mib={memory_mib():.1f}")
        scope, today, supplier, term = opening.__wrapped__(writer)
        order_url, _ = issue(writer, scope, supplier, term, "RECOVERY-SMOKE", today + timedelta(days=3))
        assert certify(writer, scope, today, 20).status_code == 200
        create(writer, LEDGER + "/movements", move(scope, today, -3))
        assert certify(writer, scope, today, 17).status_code == 200
        response = writer.post("/api/models/runs", json=scope)
        assert response.status_code == 202, response.text
        run = response.json()["id"]
        assert writer.post(f"/api/models/runs/{run}/selection", json={"model": "seasonal_naive"}).status_code == 200
        forecast = {**scope, "run_id": run, "model": "seasonal_naive", "horizon": 14}
        assert writer.post("/api/forecasts/save", json=forecast).status_code == 200
        inputs = {"version": scope["version"], "selection": {"kind": "pair", "product": "A", "store": "N"},
                  "lead_days": 3, "review_days": 4, "service_level": .95,
                  "items": [{"product": "A", "store": "N", "safety_stock": 5, "unit_cost": "2.00"}]}
        plan = calculate(writer, inputs)
        assert export(writer, inputs, plan).status_code == 200
        assert writer.post("/api/reports/schedules/daily/run").status_code == 202
        tick_report(src_engine, source.storage / "processed", source.storage / "models", cadence="daily")
        assert writer.post("/api/monitoring/run").status_code == 202
        started_job = utc_now()
        job_id, previous_lease, _ = claim(src_engine, started_job)
        with src_engine.begin() as connection:
            connection.execute(text("""INSERT INTO public.model_runs
                (id,dataset_version,product,store,seed,pipeline_version,status,started_at)
                VALUES (:id,:version,'A','N',42,'fixture','running',now())"""),
                               {"id": pending, "version": scope["version"]})
    started = perf_counter()
    archive = backup(owner, source.storage, store, LEGACY_TENANT, key)
    backup_seconds = perf_counter() - started
    manifest = verify(archive, LEGACY_TENANT, key)
    assert health(store, LEGACY_TENANT, key, 24)["healthy"]
    assert manifest["rows"]["report_snapshots"] == 1
    with src_engine.begin() as connection:
        connection.execute(text("UPDATE public.tenant_businesses SET name='After backup'"))
    src_engine.dispose()
    assert prune(store, LEGACY_TENANT, key, 1) == []
    with pytest.raises(ValueError, match="authentication"):
        verify(archive, LEGACY_TENANT, secrets.token_bytes(32))
    with pytest.raises(ValueError, match="workspace"):
        verify(archive, OTHER, key)
    crypto = Path(__file__).resolve().parents[2] / "scripts" / "recovery-crypt.mjs"
    key_file = root / "encryption.key"
    wrong_key = root / "wrong.key"
    for path in (key_file, wrong_key):
        with open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as stream:
            stream.write(secrets.token_bytes(32))
    package = root / "sealed.tar"
    with tarfile.open(package, "x") as bundle:
        bundle.add(archive, arcname=archive.name)
    ciphertext = root / "encrypted.swb"

    def crypt(mode, cipher_key, source, output):
        return command(["node", str(crypto), mode, str(cipher_key), str(source), str(output)], capture_output=True)

    result = crypt("encrypt", key_file, package, ciphertext)
    assert result.returncode == 0, result.stderr
    assert b"recovery-owner" in package.read_bytes() and b"recovery-owner" not in ciphertext.read_bytes()
    package.unlink()
    decoded = root / "decoded.tar"
    assert crypt("decrypt", wrong_key, ciphertext, decoded).returncode != 0
    assert not decoded.exists()
    damaged = root / "tampered.swb"
    raw = bytearray(ciphertext.read_bytes())
    raw[len(raw) // 2] ^= 1
    damaged.write_bytes(raw)
    assert crypt("decrypt", key_file, damaged, decoded).returncode != 0
    assert not decoded.exists()
    result = crypt("decrypt", key_file, ciphertext, decoded)
    assert result.returncode == 0, result.stderr
    recovered_store = root / "decrypted"
    recovered_store.mkdir(mode=0o700)
    with tarfile.open(decoded, "r") as bundle:
        bundle.extractall(recovered_store, filter="data")
    archive = recovered_store / archive.name
    assert verify(archive, LEGACY_TENANT, key) == manifest

    artifact = archive / next(name for name in manifest["files"] if name.startswith("artifacts/"))
    original = artifact.read_bytes()
    artifact.write_bytes(original + b"tamper")
    with pytest.raises(ValueError, match="checksum"):
        restore(failure_owner, archive, failed.storage, LEGACY_TENANT, key)
    assert not failed.storage.exists()
    artifact.write_bytes(original)
    with monkeypatch.context() as injected:
        def fail(*args):
            raise OSError("synthetic artifact copy failure")
        injected.setattr(recovery, "stream_file", fail)
        with pytest.raises(OSError, match="synthetic"):
            restore(failure_owner, archive, failed.storage, LEGACY_TENANT, key)
    assert (failed.storage / MARKER).is_file()
    failed_engine = database_engine(failure_owner)
    with failed_engine.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM dataset_versions")) == 0
    failed_engine.dispose()
    with pytest.raises(RuntimeError, match="incomplete"):
        with TestClient(create_app(failed, secure=True), base_url=ORIGIN):
            pass
    started = perf_counter()
    restore(target_owner, archive, target.storage, LEGACY_TENANT, key)
    recovered = perf_counter() - started
    with TestClient(create_app(target, secure=True), base_url=ORIGIN, headers={"Origin": ORIGIN}) as reader:
        assert login(reader, assertion(gateway, sub="recovery-owner")).status_code == 200
        assert login(reader, assertion(gateway, sub="outside")).status_code == 403
        assert reader.get(LEDGER, params=scope).json()["account"]["journal_units"] == 17
        assert reader.get(order_url).json()["status"] == "issued"
        assert reader.get(f"/api/models/runs/{run}").status_code == 200
        assert_stale(export(reader, inputs, plan), "unverifiable")
        assert export(reader, inputs, calculate(reader, inputs)).status_code == 200
        assert reader.get("/api/security/audit").json()["events"]
        assert reader.get("/api/subscription").json()["billing"][0]["reference"] == "SYNTHETIC-RECOVERY"
        assert reader.get(f"/api/models/runs/{pending}").json()["status"] == "failed"
        assert reader.get("/api/onboarding").json()["business"]["name"] == "Retail workspace"
    restored_engine = database_engine(target_owner)
    assert claim(restored_engine, started_job + LEASE) is None
    resumed_job, new_lease, _ = claim(restored_engine, started_job + LEASE + timedelta(seconds=31))
    assert resumed_job == job_id and new_lease != previous_lease
    restored_engine.dispose()
    print(f"RECOVERY backup_seconds={backup_seconds:.3f} restore_seconds={recovered:.3f} "
          f"snapshot_at={manifest['snapshot_at']} rows={sum(manifest['rows'].values())} files={len(manifest['files'])}")
