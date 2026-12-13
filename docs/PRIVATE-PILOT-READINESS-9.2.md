# Phase 9.2 private-pilot readiness

**Customer access remains blocked.** Phase 9.1 staging evidence was checkpointed locally at `9382c29`. This review incurred ₹0 and used synthetic evidence. No application code changed.

| Gate | Result | Evidence |
| --- | --- | --- |
| Local mTLS, revocation, tenant isolation, restore and rollback | PASS | Reused Phase 9.1 disposable evidence. Coordinated recovery restored 61 rows and verified 49 bundle files. |
| Local candidate image scan | PASS for scan coverage | Trivy 0.77.0 scanned the three exact local archives for vulnerabilities and secrets using advisory data updated 2026-12-13 01:11:50 UTC. No critical or high findings and no secrets detected. |
| Image hardening and target image approval | PARTIAL | API ran as UID 10001 without the SQLite extension. Nginx image specifies the nginx user. Embedded environment checks found no credential-like entries. Existing Compose evidence places API, PostgreSQL and signer behind loopback ingress. Remaining advisories require review against exact target registry digests. |
| DNS, TLS and identity enrollment | PARTIAL | Loopback and process-local name resolution passed previously. Operator procedures are ready. Actual private DNS and transport, certificate chain, device enrollment and operator-run offboarding are unverified. |
| Staging-volume encryption and encrypted-volume recovery | BLOCKED | Both Get-BitLockerVolume and manage-bde status returned access denied. No operator-attested encrypted staging mount was available. Prior authenticated archive and restore tests apply to the archive, not the host volume. |
| Independent offline custody | BLOCKED | Prior synthetic local-copy recovery passed. No separate custodian or independently held offline keys were available for a genuine drill. |

## Local scan inventory

| Image | SHA-256 image ID | Medium | Low | Unknown |
| --- | --- | ---: | ---: | ---: |
| API, migration and signer | b980d2b4c7a907aa74bc13a40fb02e37c93d9d78a158e061a059f1c91add87bf | 27 | 12 | 6 |
| Nginx frontend and ingress | 4f03ddb90dcd65a475b313d80c62cdc7e22047e2a58e376986018cb3d17514ef | 1 | 0 | 0 |
| PostgreSQL | d43be812e08ea9040996d8b001d44e43bfa77ead2ddfcd4e44746c8cd43fe176 | 0 | 0 | 0 |

API findings covered Debian libc, GCC runtime, OpenSSL and compression packages. The frontend scan reported Alpine zlib `1.3.2-r1` and listed `1.4-r0` as fixed for CVE-2026-4738. Track a supported patched base or document reviewed applicability and risk acceptance before target approval. [Alpine advisory](https://security.alpinelinux.org/vuln/CVE-2026-4738)

## Operator action required

Designate the deployment server and private network/DNS owner. Have an authorized storage operator attest the actual database, artifact, backup and plaintext staging mounts. Assign an independent custodian and observe recovery with the primary keys unavailable. Pin and review the actual deployment digests, run target enrollment and revocation tests, then rehearse coordinated recovery and rollback before explicit sign-off. Follow the [identity and recovery procedures](../deploy/PRIVATE-PILOT-IDENTITY-RECOVERY.md).
