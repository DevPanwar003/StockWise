# Forecast reliability optimization

## Selection

The first experiment used seed 825014 and four new patterns with 900 history days and two external origins each. The Phase 2.5 losses against seasonal naive were plausibly due to a combination of a three-fold sample, challenger comparison only against the aggregate winning baseline, and loss magnitude. The benchmark results alone cannot identify the cause for an individual scope. The new policy at 7 and 14 days uses up to five disjoint validation windows. Challengers need three shared windows, the existing material improvement threshold, enough paired wins against both baselines, and no worse combined MAE in the latest two windows against either baseline. Comparable challengers fall back to the stronger baseline with an uncertain status. The 30-day experimental change increased MAE from 6.49 to 7.68, so the existing selector stayed in place. These rollout decisions were frozen before the fresh confirmation.

On confirmation seed 825083, four new series and two external origins per series produced 24 origin–horizon windows and 408 targets per policy. Mean MAE gives each series equal weight. The confirmation comparison took 48.87 seconds.

| Horizon | Revised Auto | Previous Auto | Naive | Seasonal naive |
|---:|---:|---:|---:|---:|
| 7 | 5.04 | 5.45 | 10.71 | 6.89 |
| 14 | 5.00 | 4.82 | 10.20 | 6.57 |
| 30 | 5.58 | 5.58 | 9.37 | 6.44 |

Revised Auto had 10 wins, one tie and one loss against seasonal naive, and eight wins, three ties and one loss against naive. The intermittent 30-day series accounted for both baseline losses. Relative to previous Auto, there were two wins, nine ties and one loss. Three of 12 decisions were uncertain, with no unavailable forecasts. The 14-day guard remains a conservative evidence rule with mixed accuracy results. The sample is descriptive and horizons share targets.

## Calibration

A demand or intermittency detector must flag three consecutive daily checks to confirm a change. Isolated alerts remain visible as monitoring signals and do not invalidate calibration. After confirmation, bands are marked unreliable until sufficient screened, completed post-confirmation windows exist for that model and horizon. The guard may miss an abrupt shift before confirmation. Planning retains a manual fallback, and baseline safety stock reuses its existing chronological holdout method with a post-confirmation start date when applicable.

A 30-day rolling run can now use up to 3,600 observed days, allowing 22 complete, disjoint calibration windows after reserving two 30-day windows. The minimum of 19 for 95%, ranks and dependence/degeneracy checks are unchanged. Saved artifacts remain compatible.

The fresh calibration seed 825084 took 3.29 seconds. A +24 unit shift drove legacy pre-alert naive 95% daily coverage to 5/12. The guard confirmed on day 11, emitted zero bands at the early checkpoint, and recovered after 40 post-alert calibration windows. Its later external coverage was 11/12 at average width 25 units. The stable 30-day case produced 58/60 daily bands with 52/58 covered, a mean width of 24 units and cumulative coverage of 1/2. These small holdouts demonstrate availability and failure modes with wide sampling uncertainty.

## Inventory replay

The confirmation uses Phase 2.5's identical stock, lead time, supplier constraints and per-order budget across policies. For this simulation, purchase cost is 2 per purchased unit, shortage cost is 8 per lost unit and holding cost is a one-time 0.40 charge per ending unit. Costs are synthetic currency units and do not establish actual procurement costs.

| Days | Revised Auto purchasing | Shortage cost | Holding cost | Total | Prior Auto total | Naive total | Seasonal naive total |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 7 | 900.00 | 3,048.00 | 0.40 | 3,948.40 | 4,056.40 | 4,308.40 | 3,948.40 |
| 14 | 864.00 | 13,040.00 | 0.00 | 13,904.00 | 13,904.00 | 13,904.00 | 13,616.00 |
| 30 | 1,152.00 | 34,496.00 | 0.00 | 35,648.00 | 35,648.00 | 36,512.00 | 36,080.00 |

## Reproduce

From `backend` with the existing environment, run `python -B -m scripts.forecast_reliability_benchmark --seed 825083`. Set `OPENBLAS_NUM_THREADS=1` and `OMP_NUM_THREADS=1` to reproduce the bounded run. The program writes JSON to stdout and uses no database. For the initial selection experiment, pass `--seed 825014 --all-horizons`.

## Release policy

The preceding tables report the Phase 2.5A experiment. The release retains the stronger gate only at seven days. At 14 days, the confirmation MAE regressed from 4.82 to 5.00 despite a gain on the first seed. The previous 14-day policy is restored. The previous 30-day policy and new calibration safeguards stay in place. The default benchmark now evaluates the release policy. No holdouts were reused to adjust the selection thresholds.
