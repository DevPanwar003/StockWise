# StockWise v0.7.0-rc.1 release notes

## Operations workflow

- The Business Command Center brings together exact-scope inventory, forecast, purchasing and financial evidence. The Alert Center preserves transitions and deduplicates active occurrences. Missing evidence does not resolve alerts.
- Database-backed monitoring leases fence concurrent workers, recover expired runs and bound retries. Eligible baseline refreshes produce advisory candidates. Saved forecasts and manual model selections remain in place.
- The Decision Center revalidates evidence before approving an intent. Stale proposals are superseded. Approvals do not issue orders, post movements or retrain models.
- Operational History compares issued commitments with net posted receipts and compares agreed and invoiced costs for the same net billed units. Purchase outcomes require an explicit, exact-scope link to a recorded issuance event. Forecast quality measures recorded holdouts. These comparisons do not establish realized savings, stockouts avoided or causality.
- Report Center stores immutable snapshots of completed UTC periods. Sales and supplier evidence use the reporting period. Stock, forecast, commitments and decision evidence reflect capture time. Reports with incomplete evidence disclose missing metrics. CSV exports guard spreadsheet formula cells.

## Verification

- Backend coverage completed with **448 passed and two optional XGBoost skips**. The full sweep passed 432 tests and encountered 16 Windows shared-temp setup errors. All 16 affected fixtures passed with a fresh disposable pytest base. The strengthened public-mode regression also passed.
- **20 Playwright tests passed across the full sweep and focused rerun**. The full sweep passed 17. The three shell tests passed after replacing stale Reports placeholder and descriptive-copy assertions with checks for the current pages. The production build and all **four Node isolation tests** passed.
- A disposable PostgreSQL container passed migration from a fresh database through 0011, then an upgrade through 0016 with legacy workspace and supplier rows preserved. Concurrent scheduled report deduplication and the synthetic Command Center → monitoring and alerts → stale and valid approvals → manual purchase → posted receipts and invoices → immutable report and history workflow passed. The first invocation reached the final success message but Windows console encoding rejected a Unicode character. The corrected harness exited successfully. Disposable Docker resources were removed.
- Backend regressions covered lease expiry and restart recovery, stale and tampered approvals, report immutability, exact identifiers, credits and receipt corrections, and signed export revalidation. The outgoing review found no credential signature candidates, private data artifacts or unrelated files.

## Security and operating limits

- Writable mode assumes a trusted operator boundary and has no per-user authentication, role separation or tenant isolation. Protect writable deployments with an authenticated private boundary. Public read-only mode blocks sensitive operational history, inboxes, schedules, exports and writes. Scheduler workers are disabled in that mode.
- Command Center, scheduled monitoring and reports evaluate up to 20 exact series per run. Reporting has one schedule per cadence and coalesces missed periods. Job, report and audit histories need an operational retention and backup policy for long-running deployments.
- Verified outcomes cover issued purchase lines. Live forecast effectiveness outside holdouts requires separately dated evidence. Signed replenishment exports remain process-bound and must be recalculated after restart.
- The existing frontend chunk-size warning and TestClient deprecation remain. Verification used disposable data. No production migration or deployment was performed.
