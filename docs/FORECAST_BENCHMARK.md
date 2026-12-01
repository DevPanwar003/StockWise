# Independent forecast and inventory benchmark

## Reproduce

From `backend`, use the existing backend environment.

```powershell
$archive = Join-Path $env:TEMP 'stockwise-uci-online-retail-352.zip'
$report = Join-Path $env:TEMP 'stockwise-phase-2.5-results.json'
Invoke-WebRequest -Uri 'https://archive.ics.uci.edu/static/public/352/online+retail.zip' -OutFile $archive
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
python -B -m scripts.forecast_inventory_benchmark --public-archive $archive --output $report
```

Omit `--public-archive` for a synthetic-only run. The runner uses in-memory series and does not open a database or write artifacts. JSON records the source hash, timing, reasons for unavailable comparisons, selection status, daily and cumulative interval evidence, and all five metrics for every model, pattern and horizon.

## Protocol

- Freeze the shipped Phase 2.4 policies at `c78bd2f`. Select per horizon using existing rolling validation in the pre-holdout prefix. Calibrate Auto Select and both baselines in the same prefix using the shipped disjoint replay. The runner does not adapt those choices or radii after scoring starts.
- Seed the synthetic generator at 61003 and use 1,500 history days plus 60 external days. Score two origins 30 days apart and use the first 7, 14 or 30 predictions at each. Forecasts are refitted once per model per origin using only already observed history. The later origin can use the first block after it happens. Shorter horizons are nested so horizon scores are dependent. Missing or incomplete evaluation results invalidate the whole model-horizon comparison.
- Count paired MAE wins and losses, with an absolute tie tolerance of `1e-9` units. MASE uses chronological one-day naive scaling from each origin. WAPE and MASE preserve undefined denominators. Signed bias is forecast minus actual.
- Start each independent purchase decision at three times the historical mean rounded up. Keep that stock, a three-day lead time, zero manual safety stock, minimum 12 units, pack size six, maximum 120 units, and a 144-currency-unit budget identical across models. The nominal service target is 95% and the same manual buffer overrides its effect in every run. Configured unit cost is two currency units. Receipt is before demand on day four. Report lost units, fulfilled share, remaining units at the horizon relative to a zero ending target, and acquisition cost. The simulation uses the existing planner and stock timeline. It does not estimate actual supplier prices, stock or lost sales from the public dataset.
- The demand shift is an unannounced +22 units/day at the external cutoff. Stable and drifting series share identical pre-cutoff history and noise. Check daily demand and intermittency alerts after observations arrive. False-alert counts measure daily checks without an injected abrupt shift and can count the same episode more than once. Public observations have no drift labels. Conditional interval coverage divides by available predictions, while the availability denominator includes all attempted predictions.
- Public source is Chen, D. (2015), *Online Retail*, CC BY 4.0. The benchmark selects the two highest-unit UK SKU series using pre-holdout days, excludes returns, cancellations and boundary dates, keeps numeric stock codes with optional letter suffixes, and fills days without qualifying transactions with zero recorded sales. Those zeros may include closures or unavailable stock. The UK filter is a market scope. [UCI dataset and license](https://archive.ics.uci.edu/dataset/352/online%2Bretail), [dataset DOI](https://doi.org/10.24432/C5BW33).

The 30-day empirical 95% band is structurally unavailable under the shipped policy. At the 3,000-observation cap, the final split provides at most 600 observed days. Reserving two 30-day windows leaves at most 18 disjoint calibration windows, below the minimum of 19. Correlation and degeneracy screening can reduce usable evidence further. The benchmark preserves the gate.

## Measured results

The run took **140.22 seconds** including public archive parsing. It scored 54 paired origin–horizon windows and 918 observed targets per complete model policy. Repeated targets across horizons count separately. All 27 Auto Select decisions yielded forecasts, with 12 uncertain selections and zero fallback or unavailable selections. All 11 installed models completed all horizons. Optional XGBoost was unavailable for all 27 comparisons.

Auto Select MAE wins/ties/losses were **13/6/8** against naive and **14/2/11** against seasonal naive. These are descriptive comparisons across nine scopes and nested horizons, with no significance claim.

### Point accuracy

These macro means give the nine series equal weight within a horizon. Bias is signed in units and WAPE is a ratio.

| Days | Policy | MAE | RMSE | WAPE | MASE | Bias |
|---:|---|---:|---:|---:|---:|---:|
| 7 | Auto | 17.79 | 22.92 | 0.527 | 1.056 | +7.95 |
| 7 | Naive | 29.84 | 34.72 | 0.693 | 1.277 | +19.19 |
| 7 | Seasonal naive | 15.84 | 22.45 | 0.513 | 1.061 | +3.76 |
| 14 | Auto | 16.36 | 24.39 | 0.454 | 0.973 | −3.67 |
| 14 | Naive | 29.98 | 37.72 | 0.632 | 1.265 | +15.94 |
| 14 | Seasonal naive | 19.75 | 29.79 | 0.532 | 1.096 | +0.52 |
| 30 | Auto | 36.43 | 80.74 | 0.569 | 1.169 | +8.62 |
| 30 | Naive | 37.90 | 82.47 | 0.607 | 1.318 | +7.96 |
| 30 | Seasonal naive | 28.26 | 82.25 | 0.552 | 1.162 | −7.20 |

Auto MAE by pattern in units:

| Series | 7 days | 14 days | 30 days |
|---|---:|---:|---:|
| Stable | 2.52 | 2.94 | 3.14 |
| Trending | 2.85 | 2.55 | 2.55 |
| Seasonal | 2.33 | 2.49 | 1.98 |
| Intermittent | 3.71 | 2.89 | 4.50 |
| Declining | 3.79 | 2.67 | 2.69 |
| Noisy | 11.76 | 10.38 | 9.27 |
| Drifting | 13.34 | 12.95 | 14.57 |
| UCI UK 23166 | 11.93 | 21.25 | 15.75 |
| UCI UK 84077 | 107.84 | 89.12 | 273.40 |

The public scopes each had 312 historical days, with scoring starting October 10, 2011. At 30 days Auto selected naive for SKU 84077 with uncertain evidence. The higher average MAE despite more wins against seasonal naive illustrates the influence of loss magnitude. Public archive SHA-256 is `f5385cbb54bbebf7196389109c6b0621faab0c304e3702548165e71c84aede8b`.

### Interval and drift evidence

| Days | Auto daily availability per level | 80% coverage / width | 95% coverage / width | Cumulative availability per level |
|---:|---:|---:|---:|---:|
| 7 | 36/126 | 80.6% / 19.38 | 91.7% / 27.21 | 6/18 |
| 14 | 26/252 | 80.8% / 11.08 | 92.3% / 16.08 | 2/18 |
| 30 | 0/540 | Unavailable | Unavailable | 0/18 |

In the paired 7-day naive experiment, the stable and shifted series had the same 12 available daily bands and the same widths. Coverage fell from 91.7% to 41.7% at 80% nominal and from 100% to 50% at 95% nominal. At 95%, cumulative coverage also fell from 2/2 to 1/2. The 22-unit level shift was larger than the daily band radii when the first origin forecast was issued. A frozen residual distribution from before the change therefore understated errors at that origin. The mean-demand detector first alerted after eight daily observations. It fired on 9 of 920 synthetic control checks, all on noisy demand. The zero-share detector had zero false-alert checks and no alert on this mean-only shift. The public scope has no labeled change point.

### Inventory replay

Totals over the 18 independent 14-day plans observed 8,344 units of demand. Costs use the configured simulated price.

| Policy | Shortage units | Fill rate | Ending units | Purchase cost |
|---|---:|---:|---:|---:|
| Auto | 5,208 | 37.58% | 819 | 2,016 |
| Naive | 5,280 | 36.72% | 819 | 1,872 |
| Seasonal naive | 5,165 | 38.10% | 830 | 2,124 |

Auto cost 144 more than naive and avoided 72 units of shortage. Seasonal naive avoided another 43 units of shortage for 108 more. This scenario is intentionally budget constrained. Its shortfall and tradeoff depend on the chosen inventory and cost assumptions.
