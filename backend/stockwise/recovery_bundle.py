"""Authenticated, tenant-bound recovery bundles on a private operator volume."""
import hashlib
import hmac
import json
import os
from pathlib import Path, PurePosixPath
import re

from .artifact_paths import open_artifact

FORMAT = 1
CHUNK = 1024 * 1024
MARKER = ".restore-incomplete"


def private_directory(path):
    path = Path(path).absolute()
    if path != path.resolve() or not path.is_dir():
        raise ValueError("Recovery storage must be an existing, unlinked directory.")
    if os.name == "posix" and path.stat().st_mode & 0o077:
        raise ValueError("Recovery storage must grant access only to its owner.")
    return path


def member(root, relative):
    parts = PurePosixPath(relative).parts
    if (not parts or relative != "/".join(parts) or any(
        part in (".", "..") or not re.fullmatch(r"[a-zA-Z0-9_.-]+", part) for part in parts
    )):
        raise ValueError("Invalid recovery bundle member.")
    return root.joinpath(*parts)


def digest_file(path):
    digest = hashlib.sha256()
    size = 0
    with open_artifact(path, "rb") as stream:
        while block := stream.read(CHUNK):
            digest.update(block)
            size += len(block)
    return {"sha256": digest.hexdigest(), "bytes": size}


def seal(root, manifest, key):
    if len(key) < 32:
        raise ValueError("A separate recovery signing key of at least 32 bytes is required.")
    payload = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    (root / "manifest.json").write_bytes(payload)
    (root / "manifest.hmac").write_text(hmac.digest(key, payload, "sha256").hex(), encoding="ascii")


def verify(root, tenant, key):
    root = private_directory(root)
    if len(key) < 32:
        raise ValueError("A separate recovery signing key of at least 32 bytes is required.")
    with open_artifact(root / "manifest.json", "rb") as stream:
        payload = stream.read(16 * CHUNK + 1)
    with open_artifact(root / "manifest.hmac", "rb") as stream:
        signature = stream.read(65)
    if len(payload) > 16 * CHUNK or not hmac.compare_digest(
        signature, hmac.digest(key, payload, "sha256").hex().encode()
    ):
        raise ValueError("Recovery manifest authentication failed.")
    manifest = json.loads(payload)
    if manifest.get("format") != FORMAT or manifest.get("tenant_id") != tenant or manifest.get("backup_id") != root.name:
        raise ValueError("Recovery bundle does not belong to this workspace or format.")
    expected = set(manifest["files"])
    actual = {path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_symlink() or path.is_file()}
    if actual != expected | {"manifest.json", "manifest.hmac"}:
        raise ValueError("Recovery bundle members do not match the manifest.")
    for relative, evidence in manifest["files"].items():
        if digest_file(member(root, relative)) != evidence:
            raise ValueError("Recovery bundle checksum verification failed.")
    return manifest
