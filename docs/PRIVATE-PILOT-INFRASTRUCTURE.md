# Phase 9.0 private-pilot infrastructure plan

Baseline is published v0.9.0-rc.2 at f032a92. This configuration is staged for review. Customer access remains blocked.

## Sizing and budget

| Profile | CPU, RAM and storage |
| --- | --- |
| Planning floor for one small workspace | 2 x86-64 vCPU, 4 GiB RAM, 80 GiB SSD usable, plus a separate encrypted backup destination |
| Initial pilot recommendation | 4 x86-64 vCPU, 8 GiB RAM, 160 GiB SSD usable, plus separate encrypted backups and restore capacity |

Use a maintained x86-64 Linux host such as Ubuntu 24.04 LTS with Docker Engine and Compose 2.24.4 or later. Build off-host and deploy pinned images. The sizing is an estimate, not a measured minimum. The prior 250,000-row benchmark reached about 600 MiB in the Python process alone. Measure concurrent imports, training, reporting, PostgreSQL and restore on the candidate host. Budget storage for both image sets, database and artifacts, staging, a full restore and spare space. Set retention and dataset quotas from measured utilization.

As of 2026-12-13, DigitalOcean lists matching VM tiers at USD 24 and 48/month, plus USD 10/month per 100 GiB of block storage. OVHcloud India advertises a 4-vCore, 8 GB, 75 GB VPS from INR 810/month before GST. It needs additional storage for the recommended profile. Confirm region, availability, taxes, backup retention, domain and traffic costs before approval. Provider snapshots do not establish coordinated database/artifact recovery. An existing workstation or spare encrypted Linux host can run synthetic staging with no new hosting bill. Existing hardware, electricity and operator time still apply.

- [DigitalOcean compute pricing](https://www.digitalocean.com/pricing/droplets)
- [DigitalOcean storage pricing](https://www.digitalocean.com/pricing/volumes)
- [OVHcloud India VPS pricing](https://www.ovhcloud.com/en-in/vps/)

## Prepared configuration

Layer the private-pilot override after the mTLS Compose file. It requires three image references and two pre-provisioned external volume names. The volume names do not attest encryption. Verify that both resolve to encrypted mounts and keep backup and plaintext recovery staging on separate encrypted storage. Use a restricted environment file outside Git. Supply the gateway issuer, audience and exact HTTPS origin, and the TLS, CRL and password file paths from [Private HTTPS](../deploy/PRIVATE-HTTPS.md). Mount only the signed client CRL and CA chain in ingress. Keep the CA private key offline. Keep PostgreSQL on the internal network, use separate migration and non-owner runtime roles, and leave public registration and additional workspace activation disabled.

The baseline binds ingress to server loopback. For a private operator rehearsal, forward the loopback port through an authorized SSH session and resolve the certificate hostname locally to that tunnel endpoint. For a customer pilot, select and verify an approved managed private-network transport and DNS. Do not publish PostgreSQL, the signer or the API. Enroll each named identity by verified leaf-certificate fingerprint with a least-privilege role. Test membership disablement, CRL replacement and rejection of existing sessions.

## Commands for the authorized target operator

Run from repository root after setting the isolated pilot env file, pinned image references and external volume names. Review resolved ports, image digests and mounts. Do not print secret values.

```sh
dc() {
  docker compose -p stockwise-pilot --env-file /private/stockwise/pilot.env \
    -f compose.yaml -f compose.mtls.yaml -f deploy/compose.private-pilot.yaml "$@"
}
dc config --quiet
dc config --images
dc pull
dc up -d --no-build --wait db migrate api frontend certificate-signer
dc ps -a
dc exec -T frontend wget -q -O /dev/null http://127.0.0.1:8080/api/health/ready
dc up -d --no-build ingress
curl --fail --cacert server-ca.pem --cert pilot-probe.pem --key pilot-probe.key \
  https://pilot.example.internal:8443/api/health/ready
```

Before opening access, check that a missing or revoked leaf cannot reach the protected endpoint, a valid managed client can sign in, cross-workspace access is denied and only ingress is published. Run the signed and encrypted recovery workflow with writers stopped, store ciphertext off-host and verify it regularly. Assign a separate custodian for independently recoverable offline encryption and manifest keys. Agree recovery objectives and test restoration with primary keys unavailable.

For rollback, first run `dc stop ingress frontend api`. If the schema and artifact format are compatible, point the restricted environment file to the retained prior digests, rotate the coordinated gateway assertion key and use `dc up -d --no-build --wait --force-recreate migrate api frontend certificate-signer`. Keep the current CRL. For incompatible changes, restore the pre-change sealed database and artifact pair into fresh offline destinations at the matching Alembic revision, switch both external volume destinations as a unit, and then start the prior images. Verify ledger, artifacts, forecast and a fresh signed export before restarting ingress. See the [full runbook](../deploy/LOCAL-PILOT-RUNBOOK.md) and [recovery commands](../deploy/RECOVERY.md).

## Evidence and decisions

Local Docker verified mTLS, revoked certificate rejection, scoped PostgreSQL access, coordinated restore and prior-to-candidate-to-prior image rollback at migration 0022. Target host capacity, private DNS and TLS, certificate enrollment, encrypted volumes, independently held keys, exact image scans and rollback in the target topology remain unverified.

Decide whether to keep synthetic staging on existing hardware or select a budget and hosting region. Confirm who controls private networking and PKI, who operates the workspace, who independently holds recovery keys, and the acceptable recovery time and data loss.
