# StockWise v0.3.0-rc.1 release notes

## Forecasting

- Model Lab adds bounded, disjoint rolling-origin comparisons at 7, 14 and 30 days. Model selection uses chronological validation. A separate holdout reports MAE, RMSE, WAPE, MASE and signed bias. Missing observations are handled explicitly and zero denominators remain unavailable.
- Added Holt, Holt–Winters, Croston, SBA and TSB. Exact product and store scope, manual selection and saved forecast compatibility are preserved. Optional XGBoost was unavailable in the verification environment.
- Auto Select uses stronger challenger evidence at seven days. The prior 14- and 30-day policies are retained. The experimental 14-day MAE rose from 4.82 to 5.00 on the independent confirmation, and the stricter 30-day policy also regressed in the first experiment. The thresholds were frozen without holdout tuning.
- Forecast Studio shows nominal pointwise 80% and 95% bands and separately estimates horizon totals. Confirmed demand or intermittency shifts suppress stale bands. Screened, disjoint post-alert observations can eventually restore them. The 30-day run allows up to 22 calibration windows within 3,600 observations and still requires 19 for 95%. Sparse history, unsupported models and dependent errors can leave intervals unavailable. Manual safety stock remains available.

## Measured performance

The Phase 2.5 benchmark covered 918 targets across seven synthetic and two public retail series. Auto recorded 13 wins, six ties and eight losses against naive, and 14 wins, two ties and 11 losses against seasonal naive. Seasonal naive had lower mean MAE at 7 and 30 days in that benchmark. On the Phase 2.5A confirmation, the revised seven-day gate reduced mean MAE from 5.45 to 5.04 and tied seasonal naive on synthetic purchase, holding and shortage costs. The confirmation uses four series, so it does not establish general improvement.

The shifted 7-day benchmark produced five covered targets out of 12 available 95% bands before the alert. The alert confirmed on day 11. Recalibration eventually covered 11 of 12 available daily targets. In the independent stable 30-day experiment, 52 of 58 available daily targets and one of two cumulative targets were covered. This evidence measures specific test cases and does not establish nominal production coverage. [Full benchmark](FORECAST_BENCHMARK.md) · [Reliability experiment](FORECAST_RELIABILITY.md)

## Verification

- Backend 326 passed and two optional tests skipped. Playwright 16 passed, Node isolation four passed and the production build passed. The existing Starlette TestClient deprecation warning remains.
- Six synthetic portable artifacts produced by v0.2.0-rc.1 loaded and reproduced predictions exactly. Tests cover future-data exclusion, scope isolation, missing and sparse series, drift-related band suppression, fixed-origin safety stock, budget constraints and stale export receipts.
- Outgoing source and history were checked for credential signatures and private dataset paths. No matches were found. Public benchmark inputs remain outside Git.
- The disposable Compose verification passed frontend and API health, SPA fallback and CSP checks, PostgreSQL migration head `0006_inventory_snapshots`, and application-role privilege checks. Synthetic PostgreSQL integration passed activation, asynchronous model training, exact Auto selection, 7-day intervals, drift monitoring, saved forecast, budget-constrained replenishment, CSV export and tampered receipt rejection. The first smoke attempt found Docker Desktop stopped, and an integration retry exposed a missing wait in the verification harness. The final run waited for the asynchronous model and passed. Disposable networks, volumes, images and credential files were removed.
- No production deployment, database migrations or base-image vulnerability scan was performed in this phase.
