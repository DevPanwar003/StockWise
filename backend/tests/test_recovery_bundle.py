from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from stockwise.db import utc_now
from stockwise.recovery import health, prune
from stockwise.recovery_bundle import FORMAT, digest_file, seal
from stockwise.tenant_models import LEGACY_TENANT


def test_retention_only_removes_verified_expired_bundles_when_applied():
    key = bytes(range(32))
    with TemporaryDirectory(prefix="stockwise-test-retention-") as root:
        store = Path(root)
        now = utc_now()
        archives = []
        for offset in (0, 1, 2):
            at = now - timedelta(hours=offset)
            name = at.strftime("%Y%m%dT%H%M%S%fZ-") + f"{offset:032x}"
            archive = store / name
            archive.mkdir(mode=0o700)
            (archive / "fixture").write_bytes(b"synthetic recovery record")
            seal(archive, {"format": FORMAT, "backup_id": name, "tenant_id": LEGACY_TENANT,
                           "snapshot_at": at.isoformat(),
                           "files": {"fixture": digest_file(archive / "fixture")}}, key)
            archives.append(archive)
        assert health(store, LEGACY_TENANT, key, 24)["healthy"]
        (archives[2] / "fixture").write_bytes(b"invalid")
        invalid = health(store, LEGACY_TENANT, key, 24)
        assert not invalid["healthy"] and invalid["rejected"] == 1
        assert prune(store, LEGACY_TENANT, key, 1) == [archives[1].name]
        assert all(path.exists() for path in archives)
        assert prune(store, LEGACY_TENANT, key, 1, apply=True) == [archives[1].name]
        assert archives[0].exists() and not archives[1].exists() and archives[2].exists()
