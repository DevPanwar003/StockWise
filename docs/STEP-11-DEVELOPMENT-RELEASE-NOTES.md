# StockWise Step 11 development release notes

This checkpoint is for local development and synthetic pilot rehearsal. It carries no production release approval.

## Acceptance

- The backend suite reported 483 passes, 15 skips and one Windows hard-link setup failure. The hard-link regression passed on a disposable filesystem with hard-link support, for 484 passing cases across those runs.
- Two separately provisioned PostgreSQL cases passed. They covered tenant isolation and onboarding with distinct owner and runtime roles.
- Four frontend isolation cases passed. All 30 Chrome regression cases passed across the initial run and targeted reruns after obsolete selectors were corrected. The 18-route desktop and mobile audit passed all 72 combinations across dark and light themes.
- TypeScript, the production build and diff checks passed. The isolated demo included six synthetic INR series, forecasts, two purchase orders, receipts, a matched invoice and a generated report.

## Skipped coverage

The 15 skips in the broad backend run were environment-gated. The separate PostgreSQL tenant and onboarding runs covered two of those cases. Thirteen remained skipped. The remaining gates include the dedicated PostgreSQL runtime, RBAC, capacity, subscription, migration and recovery fixtures, and the real loopback HTTPS gateway certificate drill.

## Pilot blockers

A live pilot still needs confirmed deployment and recovery evidence, including trusted TLS and restricted runtime roles. Operators need to reconcile imported stock, forecast coverage, supplier quotes and invoices before relying on recommendations. Command Center limits detailed recommendations to 20 series, and a purchase plan is capped at 100 series. Pages within one plan share a budget.

Budget comparisons show the lowest tested cap and demand sensitivity. One synthetic supermarket window projected 99.3% fill under full policy funding and replayed at 94.9%. These results support planning discussions. Realized service and financial outcomes require customer evidence.

See STEP-11-MANUAL-REVIEW.md for the module-by-module checklist.
