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
