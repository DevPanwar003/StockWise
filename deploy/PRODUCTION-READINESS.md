# Phase 7.7 production-readiness decision

**Production release is blocked.** The checks below used isolated synthetic data and disposable resources. See the proposed [v0.8.0-rc.1 release notes](../docs/RELEASE-v0.8.0-rc.1.md).

## Verified controls

- The backend suite passed 468 tests with 10 skipped. Seven configured PostgreSQL checks passed separately. The Chrome suite passed 27 tests. The production build and shipped Compose smoke passed. The disposable stack reached readiness, served the SPA through the proxy, and denied an unauthenticated dataset request.
- Authentication and role checks covered signed assertions, membership revisions, CSRF, server-side authorization, last-owner protection, and isolated onboarding. PostgreSQL migration and legacy-data preservation checks ran under separate owner and restricted runtime roles. Tests exercised purchase and receipt transitions, forecasts, inventory, scheduled work, reporting and their export safeguards.
- Cache checks covered overlapping tenant IDs and an identical filter request after activating a different dataset. Concurrent checks covered the workspace rate limit, write slots and storage quota. A 100,000-row recovery drill also measured four-request warm demand p95 at 108.3 ms. This is an in-process benchmark against local PostgreSQL.
- The recovery drill verified a signed manifest and checksums, rejected another tenant and a corrupted archive, restored 49 database rows and 46 files, and rolled back an injected file-copy failure. It preserved a 17-unit ledger balance and rejected the old export signature. The snapshot boundary was 2026-12-10 15:33:35 UTC. Logical backup and restore took 0.719 s and 0.891 s, excluding target provisioning and cutover.

## Production gates

1. Provide evidence that backup and staging storage are encrypted at rest and have an independently recoverable key. StockWise's bundle authentication and checksums provide integrity. Bundle files are plaintext unless the operator supplies an encrypted volume. The disposable drill did not establish that production control.
2. Resolve or explicitly review the applicability of the seven unfixed Debian high findings in the API and migration images. The fresh scan left all findings visible. See [container verification](CONTAINER-SECURITY.md).
3. Verify the configured upstream HTTPS gateway in the target environment. Signed test assertions and isolated proxy readiness provide local evidence. A deployed identity provider and HTTPS ingress are outside this verification.

Public registration and second-tenant production activation remain disabled. No data, gateway, database or stock was activated in production.

## Phase 7.8 gate update

The encrypted archive workflow and local HTTPS fixture passed. Before production, verify encrypted staging and key recovery procedures, and validate the target identity provider and HTTPS ingress. The shared backend runtime now has three unresolved SQLite high findings and zero critical findings. Production remains blocked. See the [release gate](../docs/RELEASE-v0.8.0-rc.1.md#phase-78-release-gate).
