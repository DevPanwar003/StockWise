# StockWise v0.8.0-rc.1 development-only release notes

This candidate records the Phase 7 changes. Production sign-off remains blocked. See the [production-readiness decision](../deploy/PRODUCTION-READINESS.md).

- Trusted gateway assertions, revocable sessions, server-side workspace roles, and attributable audit events protect the existing planning and purchasing workflows.
- Dedicated databases, artifact roots and workers isolate workspaces. Operator-approved provisioning and identity-bound employee invitations preserve explicit activation controls.
- The default API and migration images use a non-root distroless Python runtime. Request limits, upload and artifact validation, redacted security logs and the restricted PostgreSQL runtime role remain in force.
- Tenant-scoped PostgreSQL recovery bundles coordinate database and artifact restores, with authenticated manifests, health checks and configurable retention.
- Demand report caching is scoped by immutable workspace artifact and filters. The final deployment image includes the verified pandas version.

## Verification

468 backend tests passed with 10 skipped. The 7 disposable PostgreSQL checks and all 27 Chrome tests passed. The production build, Compose smoke and identical-filter cache invalidation check passed. Trivy found zero critical findings and seven distinct high Debian advisories affecting both API and migration images. Frontend and PostgreSQL scans reported zero high findings.

## Synthetic demonstration coverage

The existing loopback seeder generated 1,080 historical synthetic sales rows across six product-store series, with inventory mapped from the sales file. Three series had trained and selected models. The seeder did not save planning forecasts or generate separate inventory snapshots, suppliers, purchase orders, alerts, monitoring history or report snapshots. The API returned empty collections for those operational records. The sample's January–June 2025 dates can trigger freshness safeguards. Isolated test fixtures verified those workflows without filling the demo with invented operational evidence.

Operator-managed backup encryption and the unresolved container findings remain release gates. The actual upstream gateway still needs environment-specific verification.

## Phase 7.8 release gate

**Production remains blocked.** The refreshed backend runtime scan fell from seven Debian highs to three, with zero critical findings and no suppressions. The remaining SQLite highs are CVE-2026-119373, CVE-2026-119374 and CVE-2026-119379. No fixed Debian 13 SQLite package was identified. See [container verification](../deploy/CONTAINER-SECURITY.md).

Five HTTPS/session checks passed with a temporary loopback TLS certificate and a fixture gateway. They covered forged assertions, direct API denial, secure cookies, CSRF, expiry and tenant restrictions. The live identity provider and target ingress still need environment-specific verification. One disposable PostgreSQL recovery test passed with authenticated archive encryption, wrong-key and tamper rejection, and coordinated recovery. Production key recovery and encrypted staging still need operator evidence. See [recovery](../deploy/RECOVERY.md).

The isolated demo now generates 1,080 sales rows, six saved 30-day forecasts, an active simulated inventory snapshot, six supplier terms, two issued purchase orders, a posted receipt, a matched posted invoice, alerts, a pending decision and a report. Command Center agreed with the independent CSV revenue calculation of USD 134,787.30, six forecast-ready stock series and one open order.

### Exact Phase 7.7 skips

| Test | Reason in the default suite |
| --- | --- |
| `test_forecasting.py::test_xgboost_native_json_round_trip` | Optional XGBoost absent |
| `test_insights.py::test_native_tree_shap_matches_saved_booster_prediction` | Optional XGBoost absent |
| `test_onboarding.py::test_onboarding_provisioning_invites_and_switching[postgresql]` | Missing two disposable PostgreSQL databases with separate runtime roles |
| `test_recovery.py::test_postgres_backup_restore_and_benchmark` | Missing three uniquely named disposable PostgreSQL databases |
| `test_tenants.py::test_two_workspaces_keep_requests_artifacts_and_workers_separate[postgresql]` | Missing two disposable PostgreSQL databases and restricted runtime roles |
| `test_tenants_postgres.py::test_postgres_migration_runtime_role_and_rls` | Missing disposable loopback PostgreSQL database and dedicated runtime role |
| `test_rbac.py::test_business_route_permissions_are_explicit[postgresql]` | Missing isolated PostgreSQL RBAC database. Route policy passed under SQLite. |
| `test_rbac.py::test_roles_audit_and_direct_bypass[postgresql]` | Missing isolated PostgreSQL RBAC database |
| `test_rbac.py::test_role_change_revocation_and_replay[postgresql]` | Missing isolated PostgreSQL RBAC database |
| `test_rbac.py::test_concurrent_owner_changes_leave_one_enabled_owner[postgresql]` | Missing isolated PostgreSQL RBAC database |

Seven database-dependent checks passed separately with the Phase 7.7 disposable PostgreSQL harness. Phase 7.8 reran the affected recovery check.
