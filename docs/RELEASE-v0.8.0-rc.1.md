# StockWise v0.8.0-rc.1 proposed development release notes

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
