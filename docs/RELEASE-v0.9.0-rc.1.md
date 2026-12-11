# StockWise v0.9.0-rc.1 development-only release notes

**Development candidate only. Production deployment remains blocked.** This release builds on v0.8.0-rc.1 and includes the PostgreSQL-only backend and migration runtime, a private HTTPS certificate gateway, pilot setup and operational health, configurable plans and manual billing, and reviewed business imports.

## Verified workflows

- The SQLite and disposable PostgreSQL INR pilot verified exact product-store imports, forecast evidence, stock reconciliation, replenishment, explicit purchase approval, order issue, receipt, a matched and posted INR 1,300 invoice, and reporting. The 30-day Command Center revenue reconciled to INR 107,280. Approved intent did not create an order.
- Separate disposable PostgreSQL checks verified operator-approved registration and retry, isolated tenant workspaces, subscription expiry and quotas, migration preservation through 0022, and coordinated encrypted recovery. Existing forecast, stock ledger, report, billing and export safeguards remained in the regression coverage.
- Historical capacity remains bounded by the single-worker pilot benchmark. The tested 250,000-row, five-column case reached about 600 MiB in the Python process. There is no production throughput claim.

- The separate USD demo verified six forecast-ready series, USD supplier terms, zero remaining billable quantity on a matched posted USD invoice, and USD 134,787.30 in independently reconciled synthetic sales revenue.

## Verification evidence

The default backend suite completed 460 tests on its first run. Windows denied access to a shared pytest temp directory for another 16 tests. All 16 passed when retried under a fresh disposable directory, for 476 default-suite passes. The loopback TLS test and six PostgreSQL checks passed separately, for 483 distinct backend passes.

The initial Chrome suite passed 29 of 30 tests. One import fixture assumed version 1 even when preceding tests had created versions. It now asserts against its actual dataset version and passed in a 12-test shared-workspace rerun. All 30 distinct Chrome tests passed across those runs. The production build passed. The separate seeded USD route audit passed 72 checks across 18 routes, desktop and mobile widths, and both themes. It found no root overflow, uncaught page errors or failed API responses in those runs.

## Default backend skips

| Count | What was skipped and why |
| ---: | --- |
| 2 | XGBoost artifact serialization and native TreeSHAP need the optional XGBoost dependency. |
| 1 | The real HTTPS fixture needs temporary TLS certificates. Passed separately in this phase. |
| 6 | PostgreSQL onboarding, two-tenant isolation, recovery, subscription workflow, subscription migration and INR integration need disposable loopback DSNs and restricted roles. Passed separately in this phase. |
| 4 | PostgreSQL RBAC route policy, direct authorization, session revocation and concurrent last-owner protection require an empty isolated RBAC database. The corresponding default SQLite cases ran. Prior disposable role verification was reused. |
| 1 | Pilot capacity needs a dedicated PostgreSQL benchmark database. The Phase 8.4 measurements were reused. |
| 1 | The migration/runtime-role probe requires a disposable PostgreSQL DSN and runtime password. Prior probe evidence was reused. |

## Container security

Unsuppressed Trivy 0.77.0 scans used advisory data refreshed at 2026-12-11 01:20 UTC. The shared backend runtime for API, migration and signing had 0 critical, 0 high, 26 medium, 12 low and 6 unknown findings. The shared frontend/ingress image had 0 critical, 0 high and one medium zlib finding, CVE-2026-4738. Trivy lists Alpine 1.4-r0 as the fixed version. PostgreSQL had no findings in this scan. Track the existing OpenSSL, libc, compression and GCC runtime advisories and recheck exact deployment digests before production.

## Limits and production gates

- The reusable adapter interface exists, with a bounded local CSV implementation. No live POS, ERP or accounting connector exists. Incremental sales require unique daily keys and unchanged column names. Inventory increments require the same recorded snapshot date.
- Plans are pilot policy examples. Multi-workspace plan assignment, self-service registration, automated billing and external payment verification are unavailable. Manual payment confirmation records operator intent only.
- The private mTLS implementation was verified on disposable infrastructure. The actual ingress and identity configuration, revoked-certificate operations, encrypted staging, offline key recovery and second-workspace activation still require target-environment verification. Public deployment remains disabled.
