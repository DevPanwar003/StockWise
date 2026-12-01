# StockWise Intelligence

StockWise is a retail demand and inventory planning workspace. It helps a planner turn sales and on-hand inventory records into forecasts, stock risk assessments, purchase recommendations, and comparable scenarios.

A retailer can have enough stock overall and still run out of the wrong product at the wrong store. StockWise makes it possible to trace a proposed purchase from source data and forecast evidence through lead time, safety stock, and budget constraints.

![Forecast Studio with forecasts trained on the bundled synthetic dataset](docs/screenshots/forecast-studio.png)

## Features

| Workspace | What it does |
| --- | --- |
| Data Center | Streams CSV uploads, maps fields, profiles data, and activates an immutable dataset version. |
| Demand Analytics and Statistical Lab | Explore observed demand, compare product and store volume, and inspect statistical assumptions, effect sizes, and intervals. |
| Feature Engineering Studio | Inspect historical and fixed-cutoff future features, missingness, and lag availability. |
| Model Lab and Forecast Studio | Train eligible baselines, exponential smoothing, Ridge, Random Forest, and optional XGBoost. Compare chronological backtests and export saved-model forecasts. |
| Inventory Risk and Replenishment | Examine observed or opt-in estimated stock, assess replenishment risk, and optimize a purchase plan under a budget. |
| Insights and Scenario Planner | Reconcile next-day forecasts to model inputs, inspect business evidence, and compare saved demand and inventory scenarios. |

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

Requires Docker Engine with Compose v2 and Node.js 22.12+ for the setup, seeding, and smoke scripts. From `stockwise/`:

```sh
node scripts/setup-secrets.mjs
docker compose up --build --wait
node scripts/smoke.mjs http://127.0.0.1:8080
node scripts/demo-data.mjs http://127.0.0.1:8080
```

Open [StockWise](http://127.0.0.1:8080/). Compose creates PostgreSQL first, applies Alembic migrations, waits for the API to become ready, and starts Nginx. The browser port binds to loopback. PostgreSQL and FastAPI remain on the internal network.

Optional settings live in `.env`, which you can create from [the template](.env.example). The generated secrets stay in ignored local files. For publication, backups, and smoke verification, see the [deployment guide](deploy/README.md). [Release verification](docs/RELEASE.md) records the host checks and the remaining Docker runtime check.

## Local development

Requires Node.js 22.12+ and Python 3.12+. Use two terminals from the repository root.

**Backend (PowerShell)**

```powershell
cd stockwise/backend
python -m venv .venv
.venv/Scripts/python.exe -m pip install --upgrade pip==26.3
.venv/Scripts/python.exe -m pip install -r requirements-dev.txt
.venv/Scripts/python.exe -m alembic upgrade head
.venv/Scripts/python.exe -m uvicorn stockwise.api:app --host 127.0.0.1 --port 8000
```

On macOS and Linux use `.venv/bin/python`. Install `requirements-xgboost.txt` in the same environment to enable optional XGBoost.

**Frontend**

```sh
cd stockwise
npm ci
npm run dev
```

Open [the Vite app](http://127.0.0.1:5174/). Vite proxies `/api` to the backend. To populate a fresh development workspace, run `node scripts/demo-data.mjs http://127.0.0.1:5174` from `stockwise/`. The command `node scripts/demo-data.mjs --csv` writes the synthetic source CSV to standard output.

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

In Replenishment, **Series scope** accepts a product ID, a store ID, or a pair in product-then-store order such as `SKU-1001 | STORE-01`. Matching ignores case and extra whitespace when the pair is unambiguous. Leave the field blank to include all series within the planning limit. A manual quantity reserves budget before the planner reallocates eligible packs. Enter zero to cancel an order or clear the field to restore automatic allocation. Budget totals show supplier quotes and any opt-in selling-price estimates separately.
5. Open **Insights** for evidence-linked findings and saved-model attributions. Use **Scenario Planner** to save and compare baseline and modified policies.

## ML workflow and evaluation

Training is per product and store. Features use strictly earlier observations and exact calendar lags. Forecast origins move forward in chronological order. Imputation and Ridge scaling are fitted only on the training prefix of each evaluation window. Each run uses approximately 60% training, 20% validation, and 20% holdout. Models compete on the same complete validation dates. Validation MAE and then RMSE determine a recommendation when at least two models are comparable. WAPE is left unavailable for zero-total actual demand.

The deployment artifact refits on eligible history. Multi-day forecasts use recursive steps, so the one-day backtest does not estimate multi-day forecast errors. Approximate intervals are available for exponential smoothing when sufficient holdout evidence passes its checks. Model artifact identity and forecast origin are visible in the application. Inventory Risk and Replenishment use exact-horizon holdout errors from supported baseline models for automatic safety stock. A short or constant history, an incompatible model, or an unsupported service target can leave the buffer unavailable. Replenishment accepts an explicit manual buffer, including zero. The nominal target describes cumulative demand coverage over the named window. Fill rate and earlier stockouts are separate outcomes.

## Checks

From the checkout's `backend` directory, run `.venv/Scripts/python.exe -m pytest -q` on Windows or `.venv/bin/python -m pytest -q` on macOS or Linux. From the checkout root:

```sh
npm run build
npm exec playwright install chromium
npm test
```

Playwright creates a fresh temporary SQLite workspace, listens on ephemeral loopback ports, and migrates only the isolated database before checking the production frontend build. Set STOCKWISE_TEST_PYTHON to an existing Python interpreter with the pinned test dependencies if backend/.venv is unavailable. Run node --test scripts/test-isolation.mjs from the checkout root to verify launcher environment and cleanup safeguards. To benchmark generated workloads, run `python -m scripts.benchmark` from `stockwise/backend` in the backend environment. See [release verification](docs/RELEASE.md) for measured runs and advisory checks.

## Screenshots and portfolio

- [Data Center quality report](docs/screenshots/data-center.png)
- [Demand Analytics](docs/screenshots/demand-analytics.png)
- [Forecast Studio](docs/screenshots/forecast-studio.png)
- [Inventory Risk](docs/screenshots/inventory-risk.png)
- [Business Insights](docs/screenshots/insights.png)

The [portfolio kit](docs/PORTFOLIO.md) contains the repository description, topics, video outline, and resume bullets. To regenerate screenshots from isolated synthetic data, run `npm exec playwright test -- --config playwright.portfolio.config.ts` after building.

## Limitations

StockWise is a single-workspace application. The public profile is a read-only demonstration using synthetic data. An authenticated gateway is needed to expose a private writable workspace beyond loopback. Model training uses one backend process. The app does not infer causal promotion or price effects. Inventory, service targets, and quoted costs are planning inputs with provenance. Sanitized technical logs are useful for diagnosis, and source data should still be treated as sensitive outside the synthetic demo. Promotion Lab, Reports, and Settings are future-phase pages.
