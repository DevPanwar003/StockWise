# StockWise v0.5.0-rc.1 release notes

## Purchasing and inventory

- Manage persistent suppliers and exact product and store mappings. Issue purchase orders with frozen terms and post partial deliveries, corrections, matched invoices and credit notes. Supplier scorecards use posted evidence and report insufficient samples.
- Enable ledger authority per stock item only after staging an observed opening snapshot and reconciling the movement journal against a physical count. Other items use snapshots. Ledger-backed planning uses remaining quantities on dated purchase orders, net of receipts. Stale ledger or order evidence invalidates signed exports.
- Financial Intelligence separates net posted purchase costs and credits from inventory valuation estimates based on historical costs or an entered quote.

## Verification

- Backend suite coverage completed across two invocations: 385 passed and two optional XGBoost cases skipped. Windows permissions prevented 16 cases from starting on the initial run. All 16 passed using a fresh, explicit pytest temporary directory. The existing FastAPI TestClient deprecation warning remains.
- Playwright passed all 17 tests using one worker. The initial parallel run had two failures because specs shared a single active dataset. The configuration now serializes specs. Four Node isolation tests and the production build passed.
- Disposable SQLite and PostgreSQL bootstrapped from empty and upgraded from 0006 to 0011 while preserving a seeded workspace record. SQLite verified foreign keys and individual purchasing migration steps. Docker Compose passed readiness, the app-role restriction, SPA fallback, CSP and the empty-workspace Inventory Risk API. Disposable Compose containers, volumes and project images were removed.
- Outgoing paths and added history showed no credential signatures, private data artifacts or unrelated files.

## Limitations

Ledger balances use whole units and UTC calendar days. External movement completeness requires operator attestation. Due or overdue purchase commitments are excluded from projected inbound. Financial valuation is an estimate and does not implement accounting inventory costing. Disposable PostgreSQL concurrency checks passed for competing receipts, invoice posting and credits, concurrent negative stock writes, reconciliation replay, and a reconciliation racing a stock movement. These cases use synthetic data. No production migration, stock cutover, tag or push occurred.
