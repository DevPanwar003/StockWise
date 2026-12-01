# Part 12 release verification

## Tests and deployment

| Check | Result |
| --- | --- |
| Backend Pytest with optional XGBoost installed | 68 passed. Covers ingestion, analytics, statistical inference, features, training and forecasts, inventory, replenishment, insights, scenarios, and API release controls. |
| TypeScript and Vite production build | Passed. |
| Playwright production-bundle browser tests | 13 passed, including mobile layouts, direct routes and real CSV-to-decision workflows. |
| Playwright portfolio capture | 1 passed using a seeded synthetic CSV and trained models. |
| Fresh dependency installs | npm clean install and pinned Python runtime/test install succeeded. Python dependency consistency check passed. |
| PostgreSQL 17.12 | Applied Alembic head and received HTTP 200 from API readiness against a temporary native PostgreSQL database. Verified the database owner lacked superuser, database creation, and role creation privileges. |
| npm audit and Python pip-audit | No known advisories reported for scanned packages after the Python installer update. |
| Compose configuration | `docker compose config --quiet` passed. Full image builds, startup, runtime secret mounts, Nginx smoke tests, and base-image vulnerability scans remain unverified because the verification host had no Docker daemon. |

The backend test run emitted one Starlette deprecation warning for the current TestClient HTTP transport. A clean install and local verification do not cover deployment through an HTTPS gateway.

## Performance measurements

One local Windows run with generated data, SQLite, and 100,000 rows across 250 product/store series measured the following. Each duration represents one operation in the benchmark. Peak memory is the process working-set high-water mark across the workload.

| Operation | Observed result |
| --- | ---: |
| CSV preview | 0.005 s |
| Normalization and quality profile | 13.077 s |
| Cold sales index | 2.525 s |
| Unfiltered demand analytics | 0.685 s |
| Daily feature index | 0.555 s |
| One series, seven models including XGBoost | 2.250 s |
| Peak process working set | 335.9 MiB |

SQLite used the new model-run lookup index for the dataset-version and status predicates. The index also exists on the migrated PostgreSQL schema. Internal inventory and replenishment forecasts skip interval calibration when their callers need point demand only. The public forecast endpoint retains intervals.

In a separate Chrome session against the production frontend bundle with the 1,080-row synthetic demo, the five recorded routes showed their page heading and active dataset label in 475–1,079 ms after navigation. This timing does not measure complete chart rendering. These measurements describe the tested workloads. Larger CSVs, simultaneous users and container resource limits need separate measurements. Use the [benchmark source](../backend/scripts/benchmark.py) and [portfolio capture](../scripts/portfolio.spec.ts) to reproduce the checks.

## Release boundary

The public profile is a read-only workspace for a synthetic dataset. A writable workspace requires a trusted network or an authenticating gateway. Complete the Compose startup and same-origin smoke test on a Docker host before publishing. [Deployment guide](../deploy/README.md)


## Phase 1C release candidate

**Conditional for local development and an isolated synthetic demonstration.** The current Compose configuration validates. Docker Desktop's Linux daemon was unavailable, so current PostgreSQL migrations, REPEATABLE READ concurrency, image startup, runtime secret mounts, and deployment smoke were not verified. The earlier native PostgreSQL result above applies to its recorded baseline only.

### Changes since the original baseline

- The dated timeline applies confirmed inbound before that day's demand and receives a planned order after lead time. It reports pre-receipt lost sales, depletion, first unmet demand, review shortages and ending stock separately.
- Safety stock uses exact-horizon held-out cumulative errors for compatible baselines. The lead and protection windows are calibrated separately. Short, constant, incompatible and delayed-start evidence can require a manual buffer, including zero. A nominal percentage describes cumulative coverage, with separate pathwise and fill-rate outcomes.
- Manual orders reserve budget first. Automatic allocation buys supplier-feasible packs from the residual budget and re-simulates the final quantities. Supplier quotes and explicitly enabled selling-price estimates are reported separately.
- Exact product and store selections preserve stored identifiers. Ambiguous search shows choices and scope changes invalidate old edits and plans.
- Server-authoritative CSV export authenticates the calculation receipt and verifies inputs, current evidence and results within one read transaction. A process restart or worker switch invalidates receipts. The Compose API intentionally uses a single worker.
- The standalone workflow targets a new disposable SQLite database for migrations and synthetic seeding. Browser tests use separate disposable workspaces and ignore inherited database configuration.

### Regression evidence

| Finding | Status and evidence |
| --- | --- |
| RP-001 | Resolved and verified. The order covers early review demand before late inbound. The integrated test reproduces a 20-unit need and funds 10, leaving 10 unmet. [Timeline](../backend/stockwise/inventory_timeline.py#L23) |
| RP-002 | Resolved and verified. Manual changes reserve or release budget before automatic allocation. Backend commitment tests and the browser cancellation-and-restore test pass. [Finalization](../backend/stockwise/replenishment.py#L291) |
| RP-003 | Resolved with documented limitations. A second isolated request updates inventory and old export returns 409. SQLite snapshot and tamper tests pass. PostgreSQL concurrency remains unverified. [Evidence transaction](../backend/stockwise/replenishment_api.py#L110) |
| RP-004 | Resolved and verified. Invalid numeric inputs are rejected or produce unavailable evidence. An isolated good series remains usable alongside a corrupted one. [Planning policy](../backend/stockwise/replenishment.py#L36) |
| RP-005 | Resolved and verified. Shortage urgency survives infeasible supplier restrictions. [Urgency regression](../backend/tests/test_replenishment.py#L155) |
| RP-006 | Resolved and verified. Current empty stock, depletion, and first unmet demand are separate and checked across risk and replenishment. [Events](../backend/stockwise/inventory_timeline.py#L40) |
| RP-007 | Resolved with documented limitations. Fixed-origin cumulative errors go through sample and dependence checks. Sparse or unsupported models can require a manual buffer. [Calibration](../backend/stockwise/safety_calibration.py#L109) |
| RP-008 | Resolved and verified. The launcher strips inherited database settings and resolves the checkout's own environment. [Isolation](../tests/start-preview.ts#L27) |
| RP-009 | Resolved and verified. Precision-tolerant pack rounding and executable order caps pass boundary tests. [Pack rounding](../backend/stockwise/replenishment.py#L28) |
| RP-010 | Resolved with documented limitations. Partial allocations match brute-force small cases. Larger cases may return a verified feasible solution within the time limit. [Allocation](../backend/stockwise/purchase_allocation.py#L48) |
| RP-011 | Resolved and verified. Literal and pair collisions require a choice. Exact scope stays bound to commitments and export. [Resolver](../backend/stockwise/replenishment_scope.py#L51) |
| RP-012 | Resolved with documented limitations. Quotes and proxy costs are separated. Budget compliance involving proxies remains estimated. [Cost source](../backend/stockwise/replenishment_api.py#L127) |

The integrated fixture reproduces the historical arithmetic with synthetic demand and a manual buffer. Review demand of 1,516.1482 plus 87.6704 with zero stock at receipt produces 1,603.8186 units before rounding. The whole order is 1,604 units. At 45.00 per unit, the estimated cost is 72,180.00. This verifies arithmetic with supplied values. The original moving-average artifact and residual evidence were unavailable.

### Verification and limits

- Windows with independent Python 3.12.14 and Node.js 24.22.1. Backend suite **283 passed, two optional XGBoost tests skipped**. Focused suite **197 passed**. Node.js isolation **4 passed**. Chromium **16 passed**. TypeScript, Vite build and Compose static configuration passed.
- npm reported zero advisory matches. OSV matched the original local pip 25.0.1 installer. The approved upgrade to the Dockerfile's existing pip 26.3 pin cleared the matches across the 39 installed packages. These scans exclude container base images and only reflect the queried advisory databases.
- SW-1C-001, build-context hardening. The frontend Dockerfile uses explicit COPY paths, but the build context did not exclude the generated .secrets directory. The root ignore file now excludes it, environment variants, private key extensions, and local backend storage. Static regression coverage was added. No tracked credential exposure was identified in the reviewed history.
- Fixed lead times and one confirmed inbound shipment per series remain supported. The optimizer handles up to 100 series with at most two 2.5-second solves. A feasible result can lack a proved optimum. Private writable deployments require an authenticated gateway. Public demos must use read-only synthetic data and a trusted HTTPS gateway.


## Phase 1C.1 PostgreSQL and Compose verification

Docker Desktop 4.99.0, Engine 29.9.3, and Compose 5.7.0 ran the existing deployment in approved disposable projects. Each used a fresh PostgreSQL 17.12 database, independently generated secret files, project-scoped database and artifact volumes, and an ephemeral frontend port bound to 127.0.0.1. Alembic reached `0006_inventory_snapshots` with eight tables. The application role lacked superuser, role-creation, and database-creation rights. Both image builds, container health checks, and `scripts/smoke.mjs` passed.

Synthetic ingestion, two trained model series, inventory snapshot activation, exact scope, unavailable calibration, a manual zero buffer, manual reservation, partial lots, scheduled inbound, and CSV export passed through the deployed stack. A 10-unit funded order against a 20-unit requirement left 10 review units unmet. Changed stock and saved forecasts invalidated prior receipts.

A separate PostgreSQL connection committed a new stock count of 60 while export was in progress. The export transaction reported `repeatable read` and returned the previous authenticated snapshot with 55 units. A subsequent export rejected that receipt. This verifies consistency within the read transaction. Updates may commit after its snapshot.

The single-worker Compose configuration retains process-local signing. Clients must preserve signed receipt fields verbatim and recalculate after a restart or worker switch. With ephemeral port mappings, rediscover the frontend binding following Compose restarts.

Local reruns passed 283 backend tests with two optional XGBoost skips, 16 Playwright tests, four Node.js tests, and the production build. The browser suite checks export rejection and recalculation after an unverifiable receipt. The independently installed pip is 26.3. npm and OSV reported zero advisory matches for their scanned dependencies. Container base-image vulnerability scans and external gateway verification were outside scope.

Tampered receipts and receipts from an independent API instance were rejected. After restarting the Compose API, an old receipt returned HTTP 409. A fresh calculation exported HTTP 200. The generated credential values were absent from the isolated service logs.
