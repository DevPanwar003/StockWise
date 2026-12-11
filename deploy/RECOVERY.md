# Offline workspace backup and recovery

Recovery bundles are scoped to one dedicated PostgreSQL workspace at its current Alembic revision. Keep the API and workers stopped at the source during capture and keep the destination offline throughout restore. Use a different private, encrypted backup location for each tenant. Restrict the directory to the operator and protect Windows paths with an account-only ACL. Bundle signatures authenticate content. Encryption and off-host copies are operator-managed.

Use the workspace database owner credential for these commands and a dedicated file with 32 to 128 random key bytes. Keep the key separate from the backup volume and the gateway signing key. Keep its secured copy available for restores. Run from the backend directory.

```sh
python -m stockwise.recovery backup --tenant WORKSPACE_UUID --store BACKUP_DIRECTORY --key-file KEY --offline-confirmed
python -m stockwise.recovery health --tenant WORKSPACE_UUID --store BACKUP_DIRECTORY --key-file KEY --max-age-hours 24
python -m stockwise.recovery prune --tenant WORKSPACE_UUID --store BACKUP_DIRECTORY --key-file KEY --retain 7
```

Run the health command from an operator scheduler. It exits unsuccessfully when the latest valid snapshot is stale, no snapshot exists, or a bundle fails authentication or checksum checks. The prune command displays verified candidates by default. Add `--apply` when authorized to remove those candidates. Invalid bundles stay available for investigation.

## Restore drill

1. Verify the intended workspace and the selected archive. Initialize a fresh dedicated PostgreSQL database at the archived Alembic revision using the existing migration and restricted runtime roles. Set the recovery command's database configuration to the fresh owner's connection and storage to a new, nonexistent directory with an existing parent.
2. Run `python -m stockwise.recovery restore --tenant WORKSPACE_UUID --store BACKUP_DIRECTORY --key-file KEY --archive BACKUP_ID --offline-confirmed`. The database must still contain only migration seeds. Recovery preserves IDs, sequence boundaries, ledger and audit records, saved reports and forecasts, plus database-referenced raw, normalized and model artifacts.
3. A failed restore stays offline behind an incomplete marker. The database transaction rolls back on a handled failure. For an interrupted restore, retain the marker and use a freshly prepared target for the next attempt.
4. Verify tenant identity, a reconciled ledger balance, a saved forecast, a report and an authenticated new export before any operator-led cutover. Give the runtime UID access to the restored directory and mount it only for that workspace. Rotate the gateway key during cutover. Sessions and invitations are excluded. Replenishment receipts must be regenerated after restart. Interrupted monitoring and report jobs follow existing lease recovery, while interrupted model training is marked failed on startup.

The recoverable boundary is the verified manifest snapshot timestamp. Later transactions are outside it. There is no WAL replay or automatic failover. Keep database and artifact destinations isolated from the source until explicit promotion.

## Disposable verification

The PostgreSQL 17 drill used 100,000 synthetic demand rows plus a forecast and ledger fixture. It restored 49 database rows and verified 46 bundle files. The snapshot boundary was 2026-12-10 15:18:45 UTC. A deliberately later database change was absent from the restore. Backup took 0.477 s and logical restore took 0.779 s, excluding target provisioning and cutover.

The restored ledger held 17 units. The workspace retained its trained model, forecast, report and audit history. It denied the other tenant, rejected the old export signature and generated a valid new export. A corrupted bundle was rejected before destination creation. An injected artifact-copy failure rolled back records and blocked startup. Restart marked interrupted training failed and reclaimed an expired monitoring job with a new lease.

The in-process ASGI benchmark drove 24 authenticated requests per case against disposable PostgreSQL. Reports are cached by immutable tenant artifact path and validated filters.

| Measurement | Before | After |
| --- | ---: | ---: |
| Demand report p95, one concurrent request | 286.50 ms | 36.01 ms |
| Demand report p95, four concurrent requests | 1127.90 ms | 136.06 ms |
| Dataset list p95, eight concurrent requests | 151.65 ms | 150.48 ms |
| Upload, validate and activate 100,000 rows | 5.124 s | 3.994 s |
| Peak benchmark process working set | 231.4 MiB | 230.4 MiB |

The uncached demand request took 1814.60 ms in the final run, including initial index loading. The warm result describes repeated identical requests. Import time varied without an import optimization. Measurements include the Windows test harness and local database access and exclude ingress and production traffic.

The final deployment image directly tested pandas 3.1.2 operations with NumPy 2.5.5, SciPy 1.18.1 and scikit-learn 1.9.1. The previous seven high-severity container findings still block production release.

## Phase 7.8 encrypted archive drill

The operator helper encrypts a tar archive containing the sealed recovery bundle. It uses AES-256-GCM with a fresh nonce and a separate raw 32-byte key. Keep the key outside backup storage, with an independently recoverable offline copy. Restrict the key file to the operator account using owner-only Unix permissions or a private Windows ACL. Keep it separate from the manifest signing key and record which encryption key protects each archive. Retain old keys until their archives expire.

Run these commands from the checkout on an encrypted operator staging volume. Only the ciphertext belongs in backup storage. The tar bundle and decryption staging can contain plaintext.

```sh
node scripts/recovery-crypt.mjs encrypt /private/backup.key bundle.tar bundle.swbackup
node scripts/recovery-crypt.mjs decrypt /private/backup.key bundle.swbackup restored.tar
```

After decryption, extract into a private staging directory and run the documented bundle verification before restore. The helper refuses to replace an existing target and publishes output only after authentication succeeds. The disposable PostgreSQL drill rejected wrong-key and modified ciphertext without publishing plaintext. It recovered 49 database rows and 46 bundle files and verified rollback, balances, artifacts and export behavior. Deployment still requires evidence for the encrypted staging volume and the operator's key recovery procedure.
