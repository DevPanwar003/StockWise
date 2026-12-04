# StockWise Intelligence

StockWise is a retail demand and inventory planning workspace. It helps a planner turn sales and on-hand inventory records into forecasts, stock risk assessments, purchase recommendations, and comparable scenarios.

A retailer can have enough stock overall and still run out of the wrong product at the wrong store. StockWise makes it possible to trace a proposed purchase from source data and forecast evidence through lead time, safety stock, and budget constraints.

![Forecast Studio with forecasts trained on the bundled synthetic dataset](docs/screenshots/forecast-studio.png)

## Features

| Workspace | What it does |
| --- | --- |
| Operational History | Read a unified audit timeline, review measured holdout errors, and link approved purchase intentions to issued lines and posted evidence. |
| Report Center | Schedule daily, weekly, or monthly UTC reports, generate on demand, and review, print, or export immutable snapshots. |
| Decision Center | Preview current evidence, submit a proposal, and record approval or rejection without executing actions. Pending proposals expire after 24 hours. |
| Automated monitoring | In Command Center, schedule or run bounded alert evaluations and review UTC-backed execution history in local time. |
| Alert Center | Manually evaluate exceptions and review persistent alerts, evidence and transition history. |
| Business Command Center | Review recorded sales, inventory estimates, open orders, forecast drift, and recommended actions across up to 20 exact product/store series. |
| Data Center | Streams CSV uploads, maps fields, profiles data, and activates an immutable dataset version. |
| Demand Analytics and Statistical Lab | Explore observed demand, compare product and store volume, and inspect statistical assumptions, effect sizes, and intervals. |
| Feature Engineering Studio | Inspect historical and fixed-cutoff future features, missingness, and lag availability. |
| Model Lab and Forecast Studio | Train eligible baselines, exponential smoothing, Ridge, Random Forest, and optional XGBoost. Compare chronological backtests and export saved-model forecasts. |
| Inventory Risk and Replenishment | Examine observed or opt-in estimated stock, assess replenishment risk, and optimize a purchase plan under a budget. |
| Insights and Scenario Planner | Reconcile next-day forecasts to model inputs, inspect business evidence, and compare saved demand and inventory scenarios. |

### Operational history

Operational History reads the existing audit sources. Alert response measures time to the first operator action. Resolution measures time to the first resolved event in the selected alert cohort. Recurrence counts repeat occurrences, and approval rate uses approved and rejected transitions. Forecast results compare predictions with recorded holdout observations.

An approved purchase can be linked to one issued order line with the same dataset version and exact product/store. The link is immutable. The outcome view reflects posted receipts and net invoices, including corrections and credits. It compares ordered and received units and compares agreed and invoiced costs for the same net billed quantity. These comparisons do not establish stockout prevention or realized savings.

### Automated reports

Report Center schedules previous complete UTC calendar periods. Weekly reports use Monday–Sunday. Generate Now uses the saved scope and currency. Sales and supplier metrics cover the reporting period. On-hand, purchase commitments, forecast quality and pending decisions reflect evidence at capture. Blocked capital overlaps inventory value. Missing evidence produces a partial snapshot. The scheduler coalesces missed periods.

### Decision review

Open Decision Center from the Command Center or a qualifying alert or recommendation. Preview the exact product/store scope and review the confirmed evidence, estimates and assumptions before submitting. Transfer reviews also name a distinct recipient store. A proposal records intent and leaves quantities, commercial terms and transfer feasibility to the linked workflows. Approval rechecks evidence and is blocked after the 24-hour review window or if the proposal has been superseded. The Decision Center is private to the existing writable workspace boundary.

### Automated monitoring

A writable workspace can save one interval schedule (1–10,080 minutes), optionally scoped by exact product and store IDs. Run Now uses the saved scope, even when scheduling is disabled. Work already queued or retrying can finish after disabling future intervals. The API worker coalesces missed intervals and retries a failed or expired run twice. Evaluate up to 20 series per run and narrow the scope when the limit is exceeded. A refreshed baseline requires an exact series, a compatible saved forecast and newly activated observations. Candidate projections are advisory and remain in execution history. Stored forecasts, model selections, inventory, and orders retain their existing workflows.

## Architecture

```mermaid
flowchart LR
    Browser[React and Recharts browser] --> Proxy[Nginx frontend and same-origin proxy]
    Proxy --> API[FastAPI API]
    API --> DB[(PostgreSQL metadata)]
    API --> Raw[(Raw CSV and normalized JSONL)]
    Raw --> Features[Point-in-time daily features]
    Features --> Models[Chronological training and backtests]
    Models --> Artifacts[(Verified JSON model artifacts)]
    Artifacts --> Decisions[Forecasts, stock risk, purchasing, and scenarios]
    Decisions --> API
    Migration[Alembic migration job] --> DB
```

The frontend is React, TypeScript, Vite, Tailwind CSS, and Recharts. The backend uses FastAPI, SQLAlchemy, Alembic, NumPy, SciPy, and scikit-learn. Production Compose uses PostgreSQL. Local development defaults to SQLite. [Architecture and calculation notes](ARCHITECTURE.md) cover the individual modules.

## Data sources

- Upload your own UTF-8, comma-separated CSV with a header row. Date, product ID, and units sold are required. Store, price, fractional discount, promotion, on-hand inventory, and category are optional.
- Dates use `YYYY-MM-DD`. Units, prices, and stock are nonnegative. Discounts are fractions from 0 through 1. Promotion accepts 0/1, yes/no, and true/false.
- The optional demo seeder generates deterministic synthetic sales and stock observations for six product/store series and trains three of them. It refuses workspaces containing other datasets. Screenshots use those generated inputs and actual application outputs. Overview uses a separate labeled sample fixture.
- The upload limit is 25 MiB by default. Validation also limits CSVs to 80 columns, 250,000 records, 2 million cells, and 4,096 characters per field. Missing fields, gaps, and duplicates remain reviewable.

## Quick start with Docker Compose

Requires Docker Engine with Compose v2 and Node.js 22.12+ for the setup, seeding, and smoke scripts. From the repository root:

```sh
node scripts/setup-secrets.mjs
docker compose up --build --wait
node scripts/smoke.mjs http://127.0.0.1:8080
node scripts/demo-data.mjs http://127.0.0.1:8080
```

Open [StockWise](http://127.0.0.1:8080/). Compose creates PostgreSQL first, applies Alembic migrations, waits for the API to become ready, and starts Nginx. The browser port binds to loopback. PostgreSQL and FastAPI remain on the internal network.

Optional settings live in `.env`, which you can create from [the template](.env.example). The generated secrets stay in ignored local files. For publication, backups, and smoke verification, see the [deployment guide](deploy/README.md). [Release verification](docs/RELEASE.md) records the host checks and the remaining Docker runtime check.

## Local development

Use Python 3.12 and Node.js 22.12 or later. On Windows, use PowerShell 7. Run the commands from the cloned repository root. The frontend, Vite, and Playwright configuration are at that root. Python code, Alembic configuration, and pinned requirements are in `backend/`. The project needs no sibling checkout.

**Backend (PowerShell)**

```powershell
Set-Location backend
py -3.12 -m venv .venv
& ./.venv/Scripts/python.exe -m pip install --upgrade --no-deps pip==26.3
& ./.venv/Scripts/python.exe -m pip install -r requirements-dev.txt
& ./.venv/Scripts/python.exe -m pip check

# In this terminal, discard inherited StockWise settings and target a new SQLite database.
Get-ChildItem Env:STOCKWISE_* | Remove-Item
$demo = [IO.Directory]::CreateTempSubdirectory('stockwise-demo-')
$env:STOCKWISE_STORAGE = $demo.FullName
$db = (Join-Path $demo.FullName 'stockwise.db').Replace('\', '/')
$env:STOCKWISE_DATABASE_URL = "sqlite:///$db"
if (Test-Path -LiteralPath $db) { throw 'Expected a new demo database.' }
& ./.venv/Scripts/python.exe -m alembic upgrade head
if ($LASTEXITCODE) { throw 'Demo migration failed.' }
& ./.venv/Scripts/python.exe -m uvicorn stockwise.api:app --host 127.0.0.1 --port 8000
```

If the Windows launcher is unavailable, use the full path to your Python 3.12 executable in place of `py -3.12`. On macOS and Linux create the environment with `python3.12 -m venv .venv` and use `.venv/bin/python`. Optional XGBoost uses `requirements-xgboost.txt`. Keep the temporary demo directory for the session and stop the server with Ctrl+C. Running this block again creates a separate workspace.

**Frontend and synthetic demo**

In a second PowerShell terminal at the repository root:

```powershell
npm.cmd ci
$env:STOCKWISE_API_TARGET = 'http://127.0.0.1:8000'
npm.cmd run dev -- --strictPort
```

Open [Vite development UI](http://127.0.0.1:5174/). Vite proxies `/api` to port 8000. The production preview uses port 4174 and the same proxy setting. Use a different loopback port and update the proxy if 8000 is occupied. Do not seed an existing server on an occupied port.

In a third terminal at the repository root, after verifying the new demo server is running:

```powershell
node scripts/demo-data.mjs http://127.0.0.1:5174
```

The seeder uploads synthetic demand with embedded inventory, activates the CSV, and trains and selects models for three series. It refuses a workspace containing other datasets. In Forecast Studio choose `Coffee-01` at `North`. Inventory Risk shows its synthetic inventory from the CSV. In Replenishment select the exact series, enter lead and review days, and use an explicit manual buffer if automatic calibration is unavailable. The CSV-only command `node scripts/demo-data.mjs --csv` writes the synthetic source to standard output. For a separate labelled simulated snapshot, use Data Center’s inventory snapshot workflow and confirm activation in this demo workspace.

## Environment variables

| Variable | Purpose |
| --- | --- |
| `STOCKWISE_STORAGE` | Directory for the local SQLite database and raw, normalized, and model artifacts. Defaults to `./var` in the backend. |
| `STOCKWISE_DATABASE_URL` | Optional SQLAlchemy URL. Use `postgresql+psycopg://` for an external PostgreSQL connection. SQLite is the local default. |
| `STOCKWISE_DB_HOST`, `STOCKWISE_DB_PORT`, `STOCKWISE_DB_NAME`, `STOCKWISE_DB_USER`, `STOCKWISE_DB_PASSWORD_FILE` | File-backed PostgreSQL configuration used by Compose. Use this group or the direct database URL. |
| `STOCKWISE_READ_ONLY` | Restricts mutations and original-file downloads. Use `true` on a dedicated synthetic public workspace. |
| `STOCKWISE_MAX_UPLOAD_BYTES` | CSV byte limit from 1 through 26,214,400. |
| `STOCKWISE_HOLIDAY_CALENDAR` | Optional path to a known-ahead JSON calendar containing inclusive `start`, `end`, and `holidays` dates. |
| `STOCKWISE_API_TARGET` | API origin used by the Vite development and preview servers. Defaults to `http://127.0.0.1:8000`. |
| `STOCKWISE_PORT`, `STOCKWISE_XGBOOST` | Compose browser port and optional XGBoost build toggle. |
| `STOCKWISE_POSTGRES_ADMIN_SECRET_FILE`, `STOCKWISE_POSTGRES_APP_SECRET_FILE` | Local paths to the Compose-mounted password files. |
| `STOCKWISE_BROWSER_CHANNEL`, `STOCKWISE_TEST_PYTHON` | Optional Playwright installed-browser channel and Python interpreter overrides. |

## Use the workspace

1. Upload a CSV in **Data Center**, review column mapping and quality findings, and activate the version. Corrections can be uploaded as new versions.
2. Select a product and store in **Model Lab**, train models, and review the shared validation leaderboard and holdout errors.
3. Open **Forecast Studio** for 7-, 14-, or 30-day forecasts. Use **Save forecast for planning** to set the forecast for that product and store. This replaces its prior planning forecast.
4. Use **Inventory Risk** to inspect dated stock, demand, and reorder policy. Enter lead and review periods, quotes, pack sizes, minimums, or confirmed inbound stock in **Replenishment**.

If an existing version left inventory unmapped, open its quality report in **Data Center** and select **Remap as new version**. Check that the mapped field holds end-of-day on-hand counts, review the quality report, and activate the new version. Models and planning forecasts are scoped to their original dataset version. Train the series on the new version before saving its forecast for planning.

To trace inventory on the API host, run `python -m stockwise.inventory_diagnostics` from the backend directory with the same environment as the API, or `docker compose exec api python -m stockwise.inventory_diagnostics` for Compose. The command reads the active dataset and reports the source headers, saved mapping, normalized stock coverage, and number of series with observed stock. It writes no data and redacts values by default. Use `--show-samples` only in a private terminal with permission to inspect the counts.

### Manage inventory separately

1. Open **Data Center → Manage inventory snapshots** with a sales version active. Upload the inventory CSV, enter counts for exact product/store pairs, or choose **Generate DEMO inventory**.
2. For CSVs, verify the Product ID, Store ID (when the sales version tracks stores), and On-hand stock mappings. Snapshot date, inbound quantity, and inbound arrival date are optional. Each import covers one stock date. When the CSV has no date, set the date of the count in the wizard. The date field initially shows the sales cutoff.
3. Select **Validate and save inventory draft** and review the matched rows and quality findings. Duplicates, conflicts, and invalid values block activation. Unmatched pairs are listed and excluded. Inventory uploads support up to 400 KB and 2,000 records per snapshot.
4. Select **Activate inventory** or **Replace active inventory**, then confirm. Both planning modules read the selection immediately. The snapshot replaces the embedded stock source for that sales version, so pairs absent from it display unavailable stock. Forecast availability and safety-stock evidence still depend on the existing model and data.
5. To update counts, import a revised CSV or copy reviewed actual counts to an editable manual draft. To undo the selection, reactivate a saved snapshot or choose **Reset active inventory** and confirm. Reset restores stock mapped in the sales CSV, when available, and retains the snapshot history.

Demo counts are synthetic and labeled in the UI and exports. The generator cycles through approximate half-day, six-day, 18-day, and 50-day stock coverage using each series’ recent observed demand. Forecasts can produce different outcomes from those design targets. Inbound without a date is shown but excluded from orders. Dated inbound contributes before demand on its scheduled day within the lead or review window. A newly planned order is received after lead-time demand and before review demand starts. Undated and due or overdue shipments are excluded until verified. A planner-entered inbound override replaces the snapshot shipment for that row.

In Replenishment, **Search** accepts unambiguous product, store, and combined input such as `SKU-1001 | STORE-01`. It also supports normalized substring discovery. If a literal ID competes with a pair, or normalized IDs collide, choose an exact scope from the candidates. Exact product, exact store, and exact product/store modes preserve case, punctuation, Unicode spelling, and leading zeros. Blank search covers all series within the planning limit. A manual quantity reserves budget before the planner reallocates eligible packs. Enter zero to cancel an order or clear the field to restore automatic allocation. Budget totals show supplier quotes and any opt-in selling-price estimates separately.
5. Open **Insights** for evidence-linked findings and saved-model attributions. Use **Scenario Planner** to save and compare baseline and modified policies.

## ML workflow and evaluation

Training is per product and store. Features use strictly earlier observations and exact calendar lags. Forecast origins move forward in chronological order. Imputation and Ridge scaling are fitted only on the training prefix of each evaluation window. Each run uses approximately 60% training, 20% validation, and 20% holdout. Models compete on the same complete validation dates. Validation MAE and then RMSE determine a recommendation when at least two models are comparable. WAPE is left unavailable for zero-total actual demand.

The deployment artifact refits on eligible history. Multi-day forecasts use recursive steps, so the one-day backtest does not estimate multi-day forecast errors. Approximate intervals are available for exponential smoothing when sufficient holdout evidence passes its checks. Model artifact identity and forecast origin are visible in the application. Inventory Risk and Replenishment use exact-horizon holdout errors from supported baseline models for automatic safety stock. A short or constant history, an incompatible model, or an unsupported service target can leave the buffer unavailable. Replenishment accepts an explicit manual buffer, including zero. The nominal target describes cumulative demand coverage over the named window. Fill rate and earlier stockouts are separate outcomes.

## Checks

The local verification covers the disposable SQLite workflow. PostgreSQL and Docker runtime verification require a separate authorized environment. The signed export receipt is process-local, so a restart or a request served by a different worker requires recalculating the plan. The optimizer is limited to 100 series. A feasible allocation passed the budget and supplier checks but may lack a proven cost or benefit optimum. An unavailable allocation blocks export.

From the checkout's `backend` directory, run `.venv/Scripts/python.exe -m pytest -q` on Windows or `.venv/bin/python -m pytest -q` on macOS or Linux. From the checkout root:

```sh
npm run build
npm exec playwright install chromium
npm test
```

Playwright creates a fresh temporary SQLite workspace, listens on ephemeral loopback ports, and migrates only the isolated database before checking the production frontend build. The launcher resolves `backend/.venv` from the checkout location. `STOCKWISE_TEST_PYTHON` is an optional explicit override. `STOCKWISE_BROWSER_CHANNEL=chrome` uses installed Chrome. Otherwise install Playwright Chromium with `npx playwright install chromium` when needed. Run node --test scripts/test-isolation.mjs from the checkout root to verify launcher environment and cleanup safeguards. To benchmark generated workloads, run `python -m scripts.benchmark` from `backend/` in the backend environment. See [release verification](docs/RELEASE.md) for measured runs and advisory checks.

## Screenshots and portfolio

- [Data Center quality report](docs/screenshots/data-center.png)
- [Demand Analytics](docs/screenshots/demand-analytics.png)
- [Forecast Studio](docs/screenshots/forecast-studio.png)
- [Inventory Risk](docs/screenshots/inventory-risk.png)
- [Business Insights](docs/screenshots/insights.png)

The [portfolio kit](docs/PORTFOLIO.md) contains the repository description, topics, video outline, and resume bullets. To regenerate screenshots from isolated synthetic data, run `npm exec playwright test -- --config playwright.portfolio.config.ts` after building.

## Limitations

StockWise is a single-workspace application. The public profile is a read-only demonstration using synthetic data. An authenticated gateway is needed to expose a private writable workspace beyond loopback. Model training uses one backend process. The app does not infer causal promotion or price effects. Inventory, service targets, and quoted costs are planning inputs with provenance. Sanitized technical logs are useful for diagnosis, and source data should still be treated as sensitive outside the synthetic demo. Promotion Lab, Reports, and Settings are future-phase pages.
