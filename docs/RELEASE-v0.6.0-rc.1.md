# StockWise v0.6.0-rc.1 release notes

## Planning capabilities

- Supplier lead-time intelligence reports separate first-receipt and full-fulfillment evidence as of a UTC cutoff. Open and cancelled lines are reported separately. Observed-only percentiles can understate delivery times.
- Joint safety stock pairs independent fixed-origin demand paths and supplier lead observations. It can be unavailable when evidence is sparse, stale, censored, or revised. Fixed-lead calibration and manual reserves remain available.
- Inter-store transfer advice preserves donor reserves and requires exact mappings, confirmed compatible units, dated inventory evidence, and explicit route assumptions. Allocation is greedy. Multi-supplier purchase advice uses saved quotes and a bounded optimizer for one exact destination and currency.
- Scenario engine 2 shares Replenishment's daily inventory calculations. Existing saved scenario results remain immutable. The optional joint solver compares five strategies on the same demand and starting evidence. It supports one product, one purchase destination, up to eight stores, 20 supplier quotes, 20 transfer routes, and 30 days. The solver is time-limited, and a verified incumbent after timeout is feasible only.
- Signed purchase receipts bind copied quote values to their exact saved quote revisions and recheck forecasts and inventory evidence. Manually entered values remain independent. Advisory routes and scenario results cannot be converted or exported as executable purchase plans. Export signatures are process-local, so plans need recalculation after an application restart.

## Synthetic benchmarks

- Joint safety stock increased intermittent-demand holdout coverage from 85% to 97.5% for lead time and from 87.5% to 100% for lead plus review. Buffers increased from 10 to 22 units and from 16 to 26 units. These are 40 synthetic holdout pairs per horizon.
- The joint network fixture measured estimated costs of $42.60 baseline, $27.90 purchase-only, $30.15 transfer-only, $23.75 sequential, and $18.45 joint. Sequential and joint both filled 81.25% of units. Joint transfer charges were $0.75 versus $0.25 sequential. These measurements use entered costs and synthetic paths, and do not establish realized cost or service improvements.

## Verification

- Full verification passed 415 backend tests, 17 Playwright tests, four Node isolation tests, and the production build. Two optional XGBoost tests skipped. The targeted browser test also verified that copied fields carry the quote revision and manually entered unit cost stays independent.
- Two signed-input digests matched their calculations at v0.5.0-rc.1. Backend regressions covered quote, forecast and inventory staleness, tampering, historical scenarios, snapshot and ledger evidence, exact scope, manual precedence, donor reserves, and small solver cases checked by exhaustive search.
- Disposable Docker Compose passed health, SPA fallback, CSP and restricted-role checks with PostgreSQL migration head 0011. Five PostgreSQL checks passed for concurrent receipts, concurrent invoice posting and credits, concurrent ledger balances, stale quote exports and joint scenarios. The initial probe needed a dedicated loopback verification network. Disposable resources were removed.
- The outgoing review found no credential signatures, private data artifacts or unrelated files. No production migration ran. The existing TestClient deprecation and frontend bundle-size warnings remain.
