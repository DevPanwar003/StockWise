# StockWise pilot operations

## Enable and operate

Set STOCKWISE_OPERATIONS_SUBJECT to the exact verified subject of the designated workspace owner. In the private certificate gateway this is the lowercase SHA-256 fingerprint of the enrolled DER leaf. Leave the setting unset to disable the dashboard. The owner opens **Settings → System operations**. Other owners and non-owners cannot read the dashboard or invoke recovery.

The panel shows retained CSV usage against the byte and version quotas, request and write ceilings, volume free space, and the latest monitoring and report executions. Volume pressure starts when free space is at or below 10 percent. This is a filesystem measurement, so it can include other workloads when a volume is shared. The panel shows pending executions first and preserves a bounded terminal history. A queued or retrying execution is overdue five minutes after its due time.

Use a private deployment probe for /api/health/ready. It returns a generic 503 for database or storage failures. A catalog outage can also prevent authenticated dashboard access. Alert on readiness from outside the API process. Check worker health and queued jobs before restarting. A verified operator can release an expired execution lease. The schedule lock and fencing token prevent two operators or a delayed worker from completing the same lease. A release follows the scheduler's normal retry limit and backoff, and records the actor, request and job ID in the existing audit history.

Publish backup evidence as operator-backup-health.json in the workspace storage root using the existing recovery health command. Run it offline from the operator's recovery environment with access to the manifest key, then place its JSON output atomically as an operator-owned read-only file. A nonzero health exit still produces a useful receipt when the command completed. The API never needs the backup key or archive directory. It ignores absent, invalid or cross-workspace receipts, requests a new check after 24 hours, and flags a verified snapshot older than 24 hours. Do not upload the health file as a dataset.

## Benchmark method and interpretation

Run tests/test_pilot_capacity.py with STOCKWISE_PILOT_TEST_OWNER and STOCKWISE_PILOT_TEST_RUNTIME pointing to separate roles on a new disposable loopback PostgreSQL database named swtest_*. The opt-in test checks the DSNs before migration. The fixture uses 250 daily observations per product, five CSV columns, one store and up to 1,000 products. For each file it measures upload, validation, activation, the first scoped demand read and 24 cached reads at four concurrent requests. It trains one model run and executes one scoped monitoring and daily report job while replaying the source CSV. It also checks forecast generation during another mixed batch.

These are single-host in-process ASGI timings, with PostgreSQL 17 in Docker and native ML threads bounded to one. Peak memory is the cumulative high-water mark of the Python process, including the benchmark harness. It excludes PostgreSQL, Docker, ingress and browser memory. The test does not establish a production throughput limit, a multi-worker capacity estimate or performance for wide CSV files. Reports can finish with partial evidence, which remains visible in the report.

## Measured capacity

| CSV rows | Upload / validate / activate (s) | Cold demand (ms) | Cached demand p50 / p95 (ms) | Train / generate forecast (s) | Monitor / report (s) | Python peak (MiB) |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 10,000 | 0.036 / 0.324 / 0.026 | 80 | 36.39 / 83.46 | 0.453 / 0.046 | 0.236 / 0.226 | 211.8 |
| 100,000 | 0.036 / 2.405 / 0.023 | 732 | 41.27 / 46.87 | 1.450 / 0.050 | 1.204 / 1.201 | 307.6 |
| 250,000 | 0.045 / 6.057 / 0.026 | 1,892 | 39.63 / 54.22 | 3.831 / 0.067 | 3.601 / 3.583 | 599.7 |

Validation and first access grew with file size. The 250,000-row file was 6,125,030 bytes. Wider files can reach the 2 million-cell or 25 MiB limits first. Cached results cover identical filters and do not establish latency for new filters. The benchmark trained one 250-observation product/store series per dataset, so the results do not predict bulk training duration.

Start a single-workspace pilot with one API worker, 2 vCPU and at least 2 GiB of RAM reserved for the API and its in-process jobs, plus separately sized PostgreSQL and ingress resources. This is a provisional allocation with headroom above the measured process peak. Keep the four-write ceiling and stagger bulk imports and training. Size storage for raw CSV retention, normalized artifacts, model files and backup staging. Measure production-like CPU, memory limits, disk I/O and gateway latency before changing concurrency or serving more workspaces.
