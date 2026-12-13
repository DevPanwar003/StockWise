# Controlled StockWise deployment and rollback

Production and customer access require explicit approval after the target gates below pass.

## Target checklist

- [ ] Assign an operator, a separate recovery custodian and one approved private workspace. Document the recovery-time and recovery-point objectives.
- [ ] Prepare the deployment server, private network and DNS name. Allow access only from the managed client network. Verify that ingress is the only published service.
- [ ] Install the server certificate chain for the exact HTTPS origin, trusted client CA and current CRL. Enroll each named user using the issued leaf certificate fingerprint and least-privilege membership. Test sign-in, direct API denial, logout, expiry, and removal of both a certificate and an existing session.
- [ ] Verify restricted PostgreSQL runtime and separate migration-owner roles. Check tenant boundaries and readiness with the actual target topology. Keep public registration and second-workspace activation disabled.
- [ ] Verify encryption for PostgreSQL, artifacts, backups and temporary plaintext staging. Test independent offline recovery of the archive encryption key and manifest signing key with primary key access denied. Keep gateway keys separate.
- [ ] Pin and scan the exact deployment image digests. Retain the prior image manifest and configuration. Triage findings and record approval for the exact digests used.
- [ ] Restore and rehearse rollback on a target-like private replica with synthetic data. Record elapsed time, the verified snapshot boundary, ledger and artifact consistency, and who approved the result.

## Deploy

1. Stop writers and workers for the pre-change backup. Use [offline recovery](RECOVERY.md) to capture a sealed database/artifact pair. Encrypt it, verify the archive, record the Alembic revision and retain the prior image manifest.
2. Prepare a restricted environment file and a Compose override that pins every service image by digest. Configure secret paths and the canonical origin per [Private HTTPS](PRIVATE-HTTPS.md). Keep ingress stopped while validating the configuration and checking migrations.

   ```sh
   docker compose -p stockwise-pilot --env-file pilot.env -f compose.yaml -f compose.mtls.yaml -f pinned-images.yml config --quiet
   docker compose -p stockwise-pilot --env-file pilot.env -f compose.yaml -f compose.mtls.yaml -f pinned-images.yml up -d --no-build --wait db migrate api frontend certificate-signer
   ```

3. Require a successful migration, restricted API readiness and healthy services. Start private ingress using the same Compose project and pinned override. Verify a valid client's HTTPS sign-in, revoked-client denial, tenant boundaries and one synthetic end-to-end read before granting named pilot users access.

## Roll back

1. Close ingress and stop writers and workers. Preserve the failed deployment evidence. Decide whether the prior application supports the current database revision and artifact format.
2. For a compatible revision, replace the override with the retained prior image digests and recreate the affected services against the paired volumes. Confirm each running container image ID matches the prior manifest.
3. For an incompatible revision, initialize an offline destination at the backup's Alembic revision. Restore the verified pre-change database and artifacts together. Switch both destinations as a unit. Record transactions beyond the restored snapshot boundary.
4. Keep the current valid CRL. Rotate the gateway key for both API and signer. Verify readiness, old session rejection, valid and revoked client behavior, a ledger balance, a saved forecast and a fresh signed export before reopening private ingress.
