# StockWise v0.4.0-rc.1 release notes

## Inventory intelligence

- **ABC–XYZ.** Classify exact product–store series by recorded revenue or explicit purchase quotes and by observed daily demand variability. Thresholds, ties, intermittent demand and missing observations have documented rules.
- **Inventory policy.** Review cadence, nominal service targets, monitoring priority and strategy use measured demand, compatible forecasts and explicit supplier constraints. Service targets are planning assumptions. Manual overrides remain authoritative.
- **Stock review.** Dead stock requires a consecutive observed zero-sales streak. Slow movement uses adequately covered observed history. Overstock uses observed stock and complete forecast demand. Stale counts and incomplete forecasts are flagged. Blocked capital requires a purchase quote.
- **Supplier intelligence.** Compare base quotes for a common quantity and currency against order constraints and quoted timing. Supplier-linked promised dates, completed receipts and invoices are unavailable, so observed delivery reliability, lead-time variability and paid purchase costs remain unavailable.
- **Financial intelligence.** Recorded revenue is separate from quote-valued inventory, working capital and margin. Currency confirmation is required to combine recorded prices with purchase costs. Turnover and GMROI require complete daily evidence and a nonzero inventory denominator. Holding and stockout costs use explicit assumptions.
- **Executive recommendations.** Evaluate up to 20 exact pairs at once. Above that bound, narrow the scope. Each pair receives at most one primary action sorted by urgency, evidence quality and single-series exposure. Stockout penalties and quote-based excess value are shown separately. No combined financial impact is reported.

## Release verification

- Fixed executive assessment of a complete short forecast when a longer advisory window has missing values. Observed-only stock findings now explain their evidence without implying forecast coverage.
- Phase 3 advice remains read-only. Existing stock, forecast and export provenance checks remain in force. Forecast artifact schema and loading code are unchanged from v0.3.0-rc.1. The previous release verified six legacy model artifacts.
- Outgoing paths and added history were checked for credential signatures and private data artifacts. No matches were found.
- The full local run passed 360 backend tests, 16 Playwright tests, four Node isolation tests and the production build. Two optional XGBoost tests skipped. The existing TestClient deprecation warning remains.
- The disposable Compose test passed health checks, SPA fallback and CSP. PostgreSQL reached Alembic head `0006_inventory_snapshots` and the app role was restricted. All six Phase 3 modules ran against one synthetic active dataset with a saved forecast and an active inventory snapshot. The probe verified 40 in quote-based working capital, 1,365 estimated gross margin, 45.5 period turns and 284 in assumed stockout cost. The recommendation reported one shortage and no combined exposure. The pre-existing replenishment receipt exported unchanged and a tampered receipt was rejected. Disposable resources were removed.
- The initial deployment attempt found the Docker engine stopped. The approved retry started it and passed. No production deployment, production migration or container base-image vulnerability scan ran in this phase.
