# StockWise architecture

StockWise is a standalone Vite frontend with a FastAPI backend. React Router uses the typed registry in `src/routes.ts` for navigation, breadcrumbs, and search. `src/App.tsx` owns the responsive shell and theme preference. Overview still reads the labeled sample fixture in `src/demo.ts`. Data Center is a separate lazy-loaded route under `src/data-center/`.

## Ingestion and version lifecycle

1. The browser sends the CSV bytes to `POST /api/datasets`. FastAPI streams the body to a generated staging path, enforces the upload limit, computes a SHA-256 checksum, and reads a bounded preview with header mapping suggestions. The original filename is retained only as a display label.
2. `POST /api/datasets/{id}/validate` checks the mapping and scans the source with a bounded CSV reader. It writes normalized JSON Lines separately and records the mapping and profile as a report revision. A structurally malformed record aborts validation and identifies the record to correct.
3. `POST /api/datasets/{id}/activate` requires the reviewed report revision. It updates the workspace pointer in a transaction. Older confirmed versions remain available and mappings on confirmed versions are immutable. Draft validation uses a conditional update so concurrent analysis cannot overwrite a report that changed during processing.

Alembic manages the SQLAlchemy schema for PostgreSQL and local SQLite. `dataset_versions` records version metadata, checksum, preview, mapping, report, and confirmation time. `workspace_dataset` holds the active version foreign key. Files use generated identifiers under `raw/` and `processed/` in `STOCKWISE_STORAGE`. Writes are staged and promoted before the database commit. Superseded profile artifacts are retained. Database transactions and filesystem writes have separate durability boundaries, so an abrupt process failure can leave an unreferenced artifact.

## Quality rules

The server counts exact duplicate parsed records, blank cells, invalid mapped values, calendar date gaps across the entire dataset, and potential case, Unicode, or whitespace variations in identifiers. Reported product and store counts use the distinct nonblank identifiers as submitted. Numeric outliers use 1.5× IQR fences on valid values when eight or more observations are available. A finding can overlap other findings and has up to five example records. The report marks distributions when it shows a subset of categories or months. Categorical distributions retain counts for up to 5,000 distinct values per column.

Each normalized row links back to its source CSV record. Invalid mapped values become null in normalized storage, while valid values, duplicate records, and unusual values are retained. The original CSV can be downloaded as submitted. Corrected uploads create new versions. The API does not interpret or execute any CSV cell content.

Later consumer modules can use the active version foreign key, report revision, and typed artifact schema. Each consumer will need to define its own treatment of invalid values, duplicate transactions, and calendar gaps.

## Demand analysis

`backend/stockwise/demand.py` handles analytics independently of HTTP. A two-version in-process cache indexes immutable normalized artifacts by date and source record number. The report endpoint resolves the active version on every request. Filter option and record inspection requests carry the version shown on screen, so activation in another session cannot mix records from different versions. No database schema change is needed.

`POST /api/analytics/demand` returns the active version, filtered metrics, chronological trend, comparisons, and rule-based insights. `POST /api/analytics/demand/options` pages exact identifiers for searchable filters. `POST /api/analytics/demand/records` pages matching normalized records with their original CSV record numbers and can narrow the selection to a trend period. The frontend uses Recharts and inspectable tables in `src/demand-analytics/`.

Trend pages contain up to 120 calendar periods and show missing buckets as null. Pagination affects only the timeline. Summary statistics always cover the full filtered selection. Product and group rankings use total observed units. Daily variability uses population standard deviation, and the coefficient of variation requires a nonzero mean. Daily outlier examples use 1.5× IQR fences at a minimum of eight observed days. Histogram bins include the lower bound and exclude the upper bound, with the final bin including both edges. Missing optional identifiers remain a separate comparison group.


## Statistical Intelligence Lab

The statistical endpoint at `POST /api/analytics/statistical` reuses the active-version lookup, filters, and immutable sales index. The sales index reads promotion from the existing normalized artifact. No schema migration is required.

SciPy computes a two-sided paired t-test for at least 30 paired differences with nonzero variation and absolute sample skewness at most 2. Otherwise the lab uses an exact paired sign test for at least eight non-tied pairs. With less information it returns descriptive results. The t-test reports a 95% mean-difference interval and paired Cohen effect size. The sign test reports a 95% exact interval for the positive share of non-tied pairs and the positive share minus the negative share as the effect size. Inference is nominal, exploratory, and unadjusted for multiple comparisons. Shared stores, products, dates, or neighboring weeks can weaken the independence assumption.

Correlation coefficients use complete observations for each variable pair. The plotted price sample uses a deterministic chronological stride and does not change the calculated coefficients. The active version, filter values, and deterministic calculation rules make the outputs reproducible.

## Feature Engineering Studio

`backend/stockwise/feature_registry.py` defines the feature contract. `features.py` builds a daily index over the validated artifact and generates rows independently of HTTP. Valid records contribute to the sum of units for their exact product and store on a date. Without a mapped store the series is product-level. With a mapped store, absent identifiers form a distinct unknown-store series in historical inspection. Date filters restrict only the rows displayed, so prior observations remain accessible.

Historical rows use an inclusive cutoff of target date minus one calendar day. Fixed-origin future previews use the same explicit cutoff for every horizon date. The generator also enforces strict past internally. Lags are null if their observation is missing or falls after cutoff. Rolling windows are complete calendar windows, with population standard deviations. Trend features are a 28-day least-squares slope and the difference between the two most recent complete seven-day means. Business values use the latest eligible observed day without substituting missing or conflicting values. Calendar features are deterministic, except for the operator-provided holiday calendar, which must be known ahead and complete for its declared coverage.

`POST /api/features/studio` resolves the active version, returns a page of rows and full-scope availability, and supports pinned pagination. Coverage counts distinguish missing values from unconfigured optional sources. Labels are outside the feature map and omitted from the future preview table. Immutable artifact indexes and availability summaries are cached with bounded process-local caches. Discount is an optional normalized artifact field for new validations. Existing versions and the database schema remain compatible.

## Machine learning forecasting

`backend/stockwise/forecasting.py` consumes the existing point-in-time daily series and keeps labels separate from predictors. Products and stores train independently. Baselines use exact prior-date observations or complete calendar windows. Statistical smoothing fits alpha on consecutive training observations and incorporates later observations only after their forecast. Regression estimators use prefix-fitted medians and missingness indicators. Ridge scales with prefix-fitted statistics. Random Forest and optional XGBoost use fixed hyperparameters and the recorded seed. All forecasts are constrained to nonnegative units.

Each estimator must forecast every shared validation date to enter the comparison. Eligibility uses training volume and validation input availability. A failed or incomplete holdout leaves its metrics unavailable and does not alter the validation recommendation. Holdout estimators refit on training plus validation. Deployable artifacts refit on all observed dates in the run, and their forecasts are separate from validation and holdout results.

The `model_runs` migration records run status, dataset version, configuration, results, fit duration, and explicit model selection. Server-generated run IDs scope JSON artifacts, stored by atomic rename with SHA-256 checksums. Ridge uses numeric coefficients, Random Forest uses tree arrays, and XGBoost uses its native JSON format. Artifact loading verifies run, source, seed, pipeline format, and digest before prediction. No artifact upload or executable deserialization is involved. Selected-model forecasts recreate feature inputs using the stored holiday calendar snapshot.

Holt models a changing level and additive trend. Additive Holt-Winters adds a seven-day seasonal cycle and requires at least four complete cycles for training. Croston smooths event size and interval, SBA applies its smoothing bias correction, and TSB updates occurrence probability on every observed day. These models use fixed smoothing parameters, require consecutive daily observations, and treat recorded zero demand as an observation. At forecast origin the trend and seasonal state project by lead time, while intermittent models hold their per-day rate fixed until new observations arrive. New model artifacts use the existing envelope format. Uncertainty intervals and automatic safety stock remain unavailable for these models.

### Rolling-origin Model Lab backtests

An optional `backtest_horizon` of 7, 14 or 30 days scores fixed-origin recursive forecasts on up to three disjoint selection windows and two disjoint holdout windows inside the existing chronological partitions. Shared windows require complete observed targets and enough calendar history for both baselines. Each fit and preprocessing step sees only its origin's history. Later origins can use observations that have arrived by then. Missing days leave windows unavailable.

Selection uses complete validation MAE and then RMSE, with both baselines required. Holdout scores cannot change the recommendation. Bias is forecast minus actual. WAPE uses total observed demand. MASE averages errors scaled by the origin's training-only consecutive-day naive MAE, with unavailable results for missing or zero scales. The one-day diagnostics, artifact format and Phase 1 calibration fields remain available.

Auto Select uses only the matching rolling validation report. It profiles the initial training segment using observed zero frequency, average demand interval, positive-size CV², weekly relative trend and detrended lag-seven correlation. Selection requires two complete windows and both baselines. A candidate must improve on baseline MAE by over 2% and win a majority of folds. Intermittent series require at least three validation events and over 10% improvement. Flexible alternatives outside the intermittent family must win every sparse fold. Near ties use model simplicity, demand fit and deterministic ordering. Forecast Studio resolves the newest compatible exact-series report per horizon or offers a saved baseline fallback. Manual artifact selection remains available.

### Forecast uncertainty and monitoring

New rolling runs persist bounded prediction-error replay for stateless baselines and the five Phase 2.2 state models. Replay uses disjoint fixed-origin targets after validation and reserves the last two horizons for evaluation. State updates only consume data through each origin. Each lead uses the finite-sample rank ceil((n+1)p) of absolute errors. Minimum window counts are 16 for 80% and 19 for 95%. Degenerate variation or signed lag-one correlation above 0.45 in magnitude yields unavailable evidence. The resulting intervals are pointwise and nominal. Horizon totals use separate radii of cumulative signed errors. Advanced-model protection buffers use the existing one-sided cumulative policy on matched replay evidence. Manual fallback remains available.

Drift monitoring compares consecutive 28-day demand windows for 30% mean shifts and 20-percentage-point zero-share shifts. Consecutive 14-day one-day holdout windows screen for at least 35% MAE deterioration. Each alert must also clear a two-standard-error screen. Recent signed bias is screened against 30% of MAE and two standard errors. Gaps and short histories yield insufficient evidence. The thresholds are monitoring heuristics and do not trigger retraining.

## Forecast Studio

`POST /api/forecasts/models` lists compatible trained artifacts for the exact active product and store series. `POST /api/forecasts` verifies the model checksum, source dataset, pipeline version, and series. It loads the training calendar snapshot and produces fixed-origin predictions. Existing one-day learners retain their feature order and preprocessing. A recursive overlay supplies only earlier predictions for demand lags and rolling windows after the cutoff. Price, discount, and promotion come from the last eligible observed day. The overlay never reads new actuals once the horizon begins. XGBoost loads the native booster once per forecast request.

Simple exponential smoothing supplies an approximate interval using the ETS(A,N,N) variance formula. Horizon `h` uses holdout residual standard deviation times `sqrt(1 + (h - 1) * alpha²)`. The nominal normal critical value is 1.96, with the lower prediction bound floored at zero. The screen checks sample size, consecutive dates, nondegenerate variation, residual bias, lag-one correlation, skewness, and changes in spread. These checks support an approximation and do not measure interval coverage. Other models do not reuse one-day residuals as horizon-specific intervals.

CSV download serializes the current backend result. The SVG export captures the rendered history, forecast lines, and intervals. The API and UI require no new database migration.

## Inventory risk

`POST /api/inventory-risk` reads inventory snapshots from the active normalized artifact independently of demand validity. A row with a valid product, date, and inventory value can supply stock evidence even when its units sold are invalid. Consistent repeated snapshots represent one count. The endpoint reports separate observed, estimated, and unavailable provenance with source dates and reasons.

The assessment uses the latest applicable dataset date. Inventory Risk and Replenishment prefer an explicit Forecast Studio planning forecast for the active dataset version and exact product/store series. Revision `0005_planning_forecasts` persists the run, artifact version, origin, and forecast values. When no forecast was saved for that series, the UI identifies the compatible Model Lab projection it uses. Incompatible or stale saved forecasts remain unavailable. The engine verifies artifacts before using the saved points and extends the forecast from the same origin when the policy requires more days. It can align a forecast across up to 30 unobserved days before the dataset assessment date.

Lead-time and selected-horizon totals require complete forecast coverage for their respective windows. Stockout detection stops at missing forecast dates. Automatic safety buffers use the exact-horizon calibration policy below. The policy marks depletion within lead time Critical and stock at or below the reorder point High. Stock over the excess threshold is Overstock. Stock within one forecast day above the reorder point is Medium, with the rest of the policy band Low. Health is 100 within the reorder-to-overstock band and scales down by the documented stock and threshold ratios outside it.

## Replenishment

`supply.py` shares the active snapshot, dated stock policy, verified artifact selection, and fixed-origin forecast projection with Inventory Risk. `POST /api/replenishment` accepts explicit lead and review periods of 1 to 30 days, a planning service target, optional budget, and exact-key product–store constraints. It requires complete lead and review forecasts and usable inventory and safety stock to recommend an order. Lead and protection buffers use their respective windows. Confirmed receipts arrive before demand on their scheduled day throughout the protection period. The new order arrives after lead-time demand and before first review-day demand. Pre-receipt shortfalls count as lost sales. The unrounded requirement is the largest positive cumulative review deficit or ending safety-stock deficit after accounting for dated receipts. The suggested and final planned quantities are simulated separately. Inventory Risk and Replenishment expose current empty status, first projected depletion, first unmet demand, and temporary shortages. Inventory Risk retains its legacy stockout_date field as an on-hand-only indicator for existing consumers.

The priority heuristic adds 50 times the fraction of lead demand uncovered by stock, 30 times the positive fraction of the lead-plus-one-day window remaining at forecast depletion, and four points per importance level. Importance defaults to the neutral planning value of three. The score is a prioritization rule. It does not estimate a probability, measure revenue loss, or replace a supplier quote.

Replenishment reserves valid manual commitments in exact integer cents before allocating automatic orders. Explicit zero cancels the line. Unpriced or over-budget manual commitments stop automatic allocation and block budgeted export. Configured zero prices are valid. Observed selling-price proxies require opt-in and their estimated expenditure is reported separately. Scenario Planner retains its existing whole-lot simulation policy.

The SciPy MILP uses one integer pack count, one binary activation flag, and one continuous benefit per eligible series. Positive orders obey the rounded-up supplier minimum, pack size, supplier maximum, and unrestricted recommendation. Two ULPs around a positive whole pack absorb floating-point noise. Large needs can still receive a bounded executable lot.

For the zero-order simulation let U be review-period unmet demand and D the ending safety-stock deficit. For q added units at the review boundary, the saved review units are min(U,q) and the saved ending deficit is min(D,max(0,q−U)). The default gives a saved review unit twice the weight of a saved buffer unit and multiplies both by 1 plus the existing planning priority divided by 100. This is a business heuristic. Pre-receipt missed sales never earn allocation benefit. The concave piecewise objective uses three upper bounds per line. A second solve minimizes exact priced expenditure within 1e−6 benefit units of the first solution. Equal cost and benefit use canonical product/store order and deterministic solver traversal. Solver results are checked against integer packs, supplier bounds, exact monetary totals, and the final inventory simulation.

The scope is capped at 100 series and up to two 2.5-second solver calls. A verified primary incumbent is labelled feasible when optimality is unresolved. If the cost solve times out, the planner keeps the verified primary result. Without a verified primary allocation, automatic allocation is unavailable and export is blocked. Signed receipts include policy, costs, supplier settings, commitments and calculated allocation. No schema change is required.

## Separate inventory snapshots

Revision `0006_inventory_snapshots` stores immutable reviewed batches and one active snapshot pointer per sales version. CSV, manual, and simulated inputs share normalization and exact-key validation against the sales feature index. Review records store validated rows, provenance, and quality findings. Activation and reset serialize against the same workspace row as sales activation and check the previously reviewed snapshot ID. The planning endpoints use the selected batch and retain the embedded inventory path when it is reset. This changes neither sales artifacts nor model identity. Inventory freshness is evaluated at the later of the sales cutoff and the selected snapshot date. Older counts still require the existing opt-in estimation policy.



Purchase plans carry a deterministic SHA-256 evidence ID and a server-authenticated calculation receipt. The ID covers policy version, canonical planning inputs, active sales and inventory identity, in-scope model and forecast evidence, and the computed result. Saving an inactive snapshot or changing an unrelated series does not invalidate the plan. Replacing the active snapshot or changing saved evidence in scope is treated conservatively as a change even when order quantities happen to match.

CSV export recalculates the submitted inputs and compares the receipt within one SQLite read transaction or a PostgreSQL REPEATABLE READ transaction. The CSV is generated from that same result. Artifact reads verify the content digest. This provides consistency as of the export transaction snapshot. It does not freeze the workspace after that snapshot or guarantee that active stock was physically counted recently. Receipts are signed with a process-local key, so restarting the API or switching workers requires recalculation. No purchase plans or signing secrets are persisted.

### Purchase scope and identifier identity

Purchase-plan requests accept a legacy text `scope` or an exact `selection` with a product, store, or pair kind. The resolver surfaces literal and combined interpretations when both exist. Exact spelling takes precedence within a kind. Normalized text is used for discovery. Normalized collisions require a choice, and the original tuple remains authoritative for stock, forecast, item settings, and allocation. Receipt input fingerprints include the exact mode and identifiers. CSV metadata records the requested scope. Inventory Risk uses its separate substring filter and has no combined-scope parser.

### Safety-stock calibration

Inventory Risk uses an exact lead-time buffer. Replenishment estimates lead-time and lead-plus-review buffers separately. A planner-entered buffer, including zero, overrides both replenishment estimates. Reorder point adds the lead-time buffer to lead-time demand. The protection buffer is an ending-stock target in the existing dated receipt simulation. Inventory Risk reuses its lead-time buffer in the separate overstock heuristic.

For naive, seasonal naive and moving average, the API verifies the saved artifact and replays its stateless recursion at historical origins in the original test partition. Only information at or before each origin enters predictions. Actual-minus-forecast sums keep systematic underforecasting in the residuals. Fitted models and delayed-start planning windows lack compatible evidence and report automatic calibration as unavailable. Existing one-step scores and Forecast Studio intervals remain separate. Scenario Planner retains its existing one-step approximation for hypothetical changes.

The replay examines at most the most recent 600 calendar days of that partition. It counts candidate windows with complete actuals and greedily takes the most recent valid non-overlapping windows. The sample size shown is the retained block count. Separation prevents shared outcome days and does not establish independence. At least 20 blocks are required, with absolute sample correlation at lags 1–3 at most 0.4 and measurable error variation. Missing days are excluded as gaps. Constant residuals, even zero, leave automatic uncertainty unavailable. The screens cannot prove exchangeability or future stability.

For n usable errors and nominal target p, the buffer is max(0, the ceil((n+1)p)-th smallest signed error). If the rank exceeds n, the target is unsupported. The conventional normal formula z(p) × daily error standard deviation × sqrt(h) requires appropriately independent, unbiased, stationary normal daily innovations for this horizon. The planning APIs do not infer that condition from their one-step holdout scores.

Cycle service level describes the chance of a cycle without a stockout. Fill rate describes the share of demand fulfilled. Pathwise protection checks availability on every day and depends on receipt timing. The calibrated target refers to coverage of the total error at the end of a stated horizon. Historical coverage requires separate evaluation observations. The API reports nominal targets and sample sizes, without claiming measured coverage or guaranteed service.

A 512-entry process-local cache reuses residual blocks by immutable processed revision, source hash, exact product/store, verified artifact, holdout dates and horizon. The plan evidence binds the method, horizon, evidence digest and target. CSV export re-verifies the plan and adds calibration provenance columns.

## Explainability and business insights

`POST /api/insights/model` checks the active dataset and exact series, verifies the saved model artifact, and reconstructs the next-day feature row with the training calendar snapshot. Ridge attribution uses the fitted intercept and standardized feature contributions. Forest attribution telescopes child-minus-parent prediction changes along each tree path. XGBoost uses native TreeSHAP contribution output with the original transformed column order. Missingness indicators are shown separately. An explicit nonnegative-floor adjustment reconciles signed raw contributions to the deployed forecast. Global importance summarizes artifact behavior on the most recent 90 historical feature rows at most. The sample is not a new holdout. Actual-versus-forecast figures come from the original saved holdout run.

`POST /api/insights` computes rule-based findings over the selected observed sales window. Thresholds, evidence values, required coverage, and limitations are included in the response. Observational differences and model attributions are presented independently. Exact-series risk findings reuse the Inventory Risk engine with observed inventory, a disclosed seven-day lead, and a 95% planning service target. No database migration or additional SHAP package is required.

## Scenario Planner

`POST /api/scenarios/simulate` loads the active inventory snapshot and verifies each selected saved artifact through the shared supply module. It obtains forecasts once through the maximum required policy horizon. The baseline and modified policies call the same replenishment and budget functions. Modified demand is multiplied by the explicitly supplied demand and promotion factors. The same factor scales holdout error magnitudes for statistical safety stock. Manual buffers remain fixed. Discount applies to the observed selling-price reference used for the optional revenue calculation.

The fixed 30-day mathematical simulation consumes demand against available stock and then receives the planned order on the lead-time day. Unmet units represent stockout exposure. Any portfolio value requiring missing evidence is unavailable, with a supported-series count. Pricing and revenue are conditional projections. Tax, returns, margin, inbound orders, substitution, and causal price elasticity are outside the model.

Alembic revision `0003_scenario_runs` persists immutable result snapshots. A preview becomes saved when named. It stores the active dataset/version fingerprint, series stock provenance, quoted and observed price evidence, model artifact hashes, source forecast, calculation version, and both policy outputs. Cross-snapshot comparison checks the shared evidence and differences the stored modified metrics.

## Production profile

Nginx serves the production SPA and proxies the API on the same origin. Compose keeps the API and PostgreSQL on a private network. An Alembic service runs migrations before the API accepts traffic. Dataset and model artifacts share a persistent volume, with their metadata stored in PostgreSQL. Revision `0004_model_series` adds an index for model selection by dataset version, status, and completion time.

The readiness endpoint checks database access and artifact storage. The read-only demo profile enforces mutation and source-download restrictions at the API, while retaining analytical computations and transient scenario previews. It uses the same measured and model-driven endpoints as the writable profile. [Deployment and operations](deploy/README.md)
