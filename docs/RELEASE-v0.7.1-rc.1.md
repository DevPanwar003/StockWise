# StockWise v0.7.1-rc.1 release notes

## User interface

- The shared shell adds collapsible navigation groups, clearer states, and keyboard-accessible table regions with sticky headers. Overview explicitly labels its illustrative figures and links to the active workspace.
- Feature Studio groups columns and explains missing inputs. Statistical Lab leads with results and charts. Model Lab brings saved forecasts and comparison evidence forward. Insights adds an interactive ABC–XYZ heatmap and category contribution bars.
- Command Center KPIs link to action. Forecast intervals display only when supported. Inventory Risk exposes the stockout timeline. Purchase planning and scenarios surface their summaries, while alerts, decisions, history and reports make status and coverage easier to inspect.
- Settings persists browser-local display preferences and workspace naming. Indian and international grouping, locale, date style and display timezone preserve recorded values and currency codes. Schedules still run in UTC. Promotion Lab uses the existing observational study.

## Verification

- All 22 integrated Chrome tests passed. They cover upload and analysis, forecasting, verified replenishment export, explicit order issuance and receipts, decision approval, reports, operational history and Settings persistence.
- All 18 routes loaded on an isolated synthetic workspace at 1440, 390 and 320 px in both themes, for 108 route views. No page exceptions, error-level console messages, failed API responses, page-wide overflow, or unlabeled visible form controls were observed in the route audit.
- Keyboard checks covered skip navigation, drawer dismissal and focus return, workspace groups, chart tooltips and scrollable table focus. The eight sampled color-token pairs in each theme met 4.5:1. Eight desktop and mobile screenshots were captured from the synthetic workspace.
- Production build and Git diff checks passed. Backend files match the published baseline, so Phase 6.7 verification was reused with 448 passed and two optional XGBoost tests skipped. No migration or deployment ran.

## Limits

- Dense evidence tables still use horizontal scrolling. Tested accessibility checks are representative. The existing chart-bundle size advisory remains.
- Translation, currency conversion and server-wide preferences remain unavailable.
- Evidence limits, UTC schedule definitions, signed export revalidation and explicit transaction controls carry forward unchanged.
