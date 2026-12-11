"""Offline recovery commands for dedicated PostgreSQL workspaces."""
import argparse
import hashlib
import json
from datetime import datetime
from pathlib import Path
import re
from shutil import rmtree
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4
from time import perf_counter

from sqlalchemy import make_url, text

from .artifact_paths import open_artifact, uuid_path
from .config import Settings
from .db import database_engine, timestamp, utc_now
from .model_api import MODEL_KEYS
from .recovery_bundle import CHUNK, FORMAT, MARKER, digest_file, member, private_directory, seal, verify
from .recovery_database import (
    describe, dump_table, fresh_target, lock_scope, restore_rows, revision, sequence_positions,
)


def pg_engine(url):
    if make_url(url).get_backend_name() != "postgresql":
        raise ValueError("Recovery requires a dedicated PostgreSQL workspace database.")
    return database_engine(url)


def artifact_references(connection):
    for dataset in connection.execute(text("SELECT id, sha256, report_id FROM public.dataset_versions")):
        yield uuid_path(Path("raw"), dataset.id, ".csv").as_posix(), dataset.sha256
        if dataset.report_id:
            yield uuid_path(Path("processed"), dataset.report_id, ".jsonl").as_posix(), None
    for run in connection.execute(text("SELECT id, result FROM public.model_runs WHERE status='completed'")):
        for model in (run.result or {}).get("models", []):
            checksum = model.get("artifact_version")
            if checksum:
                if model["model"] not in MODEL_KEYS:
                    raise ValueError("A saved model references an unsupported artifact name.")
                directory = uuid_path(Path("models"), run.id)
                yield (directory / (model["model"] + ".json")).as_posix(), checksum


def stream_file(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    size = 0
    with open_artifact(source, "rb") as incoming, destination.open("xb") as outgoing:
        while block := incoming.read(CHUNK):
            outgoing.write(block)
            size += len(block)
            digest.update(block)
    return {"sha256": digest.hexdigest(), "bytes": size}


def backup(url, storage, store, tenant, key):
    tenant = str(UUID(str(tenant)))
    store = private_directory(store)
    storage = Path(storage).resolve()
    if storage == store or storage in store.parents or store in storage.parents or (storage / MARKER).exists():
        raise ValueError("Use a private backup directory outside the workspace and a healthy source.")
    identifier = utc_now().strftime("%Y%m%dT%H%M%S%fZ-") + uuid4().hex
    engine = pg_engine(url)
    try:
        with TemporaryDirectory(dir=store, prefix=".partial-") as temporary:
            stage = Path(temporary)
            (stage / "db").mkdir()
            manifest = {"format": FORMAT, "backup_id": identifier, "tenant_id": tenant, "rows": {}, "files": {}}
            with engine.begin() as connection:
                connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
                tables = describe(connection, tenant)
                manifest["schema"] = revision(connection)
                manifest["snapshot_at"] = timestamp(connection.scalar(text("SELECT transaction_timestamp()")))
                with connection.connection.driver_connection.cursor() as cursor:
                    lock_scope(cursor, tables, "SHARE")
                    manifest["sequences"] = sequence_positions(cursor, tables)
                    for table in tables:
                        relative = f"db/{table}.copy"
                        file = stage / relative
                        manifest["rows"][table] = dump_table(cursor, table, tenant, file)
                        manifest["files"][relative] = digest_file(file)
                for relative, checksum in dict(artifact_references(connection)).items():
                    saved = "artifacts/" + relative
                    evidence = stream_file(member(storage, relative), member(stage, saved))
                    if checksum is not None and evidence["sha256"] != checksum:
                        raise ValueError("A database-referenced artifact failed its stored checksum.")
                    manifest["files"][saved] = evidence
            seal(stage, manifest, key)
            destination = store / identifier
            stage.rename(destination)
            return destination
    finally:
        engine.dispose()


def restore(url, archive, storage, tenant, key):
    tenant = str(UUID(str(tenant)))
    archive = private_directory(archive)
    manifest = verify(archive, tenant, key)
    target = Path(storage).absolute()
    if (target != target.resolve() or target.exists() or not target.parent.is_dir()
            or archive in target.parents or target in archive.parents):
        raise ValueError("Restore into a new, disjoint artifact directory.")
    engine = pg_engine(url)
    try:
        with engine.begin() as connection:
            tables = describe(connection, tenant)
            if revision(connection) != manifest["schema"] or set(tables) != set(manifest["rows"]):
                raise ValueError("Recovery requires the same Alembic revision and table inventory.")
            with connection.connection.driver_connection.cursor() as cursor:
                lock_scope(cursor, tables, "ACCESS EXCLUSIVE")
                fresh_target(cursor, tables)
                target.mkdir(mode=0o700)
                marker = target / MARKER
                marker.write_text(manifest["backup_id"], encoding="ascii")
                restore_rows(cursor, tables, archive, manifest)
            if connection.execute(text("SELECT id FROM public.tenants")).scalars().all() != [tenant]:
                raise ValueError("Restored catalog is outside the requested workspace.")
            references = dict(artifact_references(connection))
            expected = {f"db/{table}.copy" for table in tables} | {"artifacts/" + name for name in references}
            if expected != set(manifest["files"]):
                raise ValueError("Restored database and artifact manifests disagree.")
            for relative, checksum in references.items():
                name = "artifacts/" + relative
                evidence = stream_file(member(archive, name), member(target, relative))
                if evidence != manifest["files"][name] or checksum is not None and evidence["sha256"] != checksum:
                    raise ValueError("Restored artifact does not match its recovery evidence.")
        marker.unlink()
        return manifest
    finally:
        engine.dispose()


def bundles(store):
    return [path for path in private_directory(store).iterdir()
            if re.fullmatch(r"[0-9]{8}T[0-9]{12}Z-[a-f0-9]{32}", path.name)
            and path.is_dir() and not path.is_symlink()]


def verified_bundles(store, tenant, key):
    verified = []
    failures = 0
    for path in bundles(store):
        try:
            manifest = verify(path, tenant, key)
            verified.append((datetime.fromisoformat(manifest["snapshot_at"]), path))
        except (OSError, ValueError, KeyError):
            failures += 1
    return sorted(verified, reverse=True), failures


def health(store, tenant, key, max_age_hours):
    if max_age_hours < 1:
        raise ValueError("Recovery age threshold must be positive.")
    valid, rejected = verified_bundles(store, tenant, key)
    latest = valid[0][0] if valid else None
    age = (utc_now() - latest).total_seconds() / 3600 if latest else None
    return {"healthy": age is not None and 0 <= age <= max_age_hours and not rejected,
            "latest_verified_at": timestamp(latest), "age_hours": age, "verified": len(valid),
            "rejected": rejected, "max_age_hours": max_age_hours}


def prune(store, tenant, key, retain, *, apply=False):
    if retain < 1:
        raise ValueError("Retain at least one verified backup.")
    valid, _ = verified_bundles(store, tenant, key)
    candidates = [path for _, path in valid[retain:]]
    if apply:
        for path in candidates:
            verify(path, tenant, key)
            rmtree(path)
    return [path.name for path in candidates]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("backup", "restore", "health", "prune"))
    parser.add_argument("--tenant", type=UUID, required=True)
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--key-file", type=Path, required=True)
    parser.add_argument("--archive", metavar="BACKUP_ID")
    parser.add_argument("--offline-confirmed", action="store_true")
    parser.add_argument("--max-age-hours", type=int, default=24)
    parser.add_argument("--retain", type=int, default=7)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    with open_artifact(args.key_file, "rb") as source:
        key = source.read(129)
    if not 32 <= len(key) <= 128:
        parser.error("Use a dedicated recovery key file containing 32 to 128 random bytes.")
    tenant = str(args.tenant)
    started = perf_counter()
    if args.action in {"backup", "restore"}:
        if not args.offline_confirmed:
            parser.error("Stop API processes and workers before confirming offline recovery.")
        settings = Settings.from_environment()
        if args.action == "backup":
            archive = backup(settings.database_url, settings.storage, args.store, tenant, key)
            result = {"backup": archive.name}
        else:
            if not re.fullmatch(r"[0-9]{8}T[0-9]{12}Z-[a-f0-9]{32}", args.archive or ""):
                parser.error("Specify a sealed --archive backup ID in --store.")
            manifest = restore(settings.database_url, args.store / args.archive, settings.storage, tenant, key)
            result = {"backup": manifest["backup_id"], "snapshot_at": manifest["snapshot_at"],
                      "rows": sum(manifest["rows"].values())}
    elif args.action == "health":
        result = {**health(args.store, tenant, key, args.max_age_hours),
                  "tenant": tenant, "checked_at": timestamp(utc_now())}
    else:
        result = {"applied": args.apply, "expired": prune(args.store, tenant, key, args.retain, apply=args.apply)}
    print(json.dumps({**result, "elapsed_seconds": round(perf_counter() - started, 3)}))
    if args.action == "health" and not result["healthy"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
