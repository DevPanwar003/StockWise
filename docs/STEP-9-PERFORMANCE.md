# Step 9 forecast and replenishment performance

Run `python -B -m scripts.pilot_optimization` from `backend` in the project environment. The benchmark leaves fixtures unchanged. It uses two disjoint 30-day windows immediately before the inspected Step 8 window. Within each window, three fixed-origin 10-day forecasts are scored. Model selection uses three earlier 10-day folds, freezes the chosen model per series, and refits using only the known prefix at each forecast origin. The challenger must lower validation MAE by more than 5% versus seasonal naive.

The fixed sample starts with the first 12 products in each store and requires a unique, complete observed segment across training, validation and both replay windows. Missing and duplicate records exclude series from this comparison. The eligible counts were 3/12 retail, 4/12 bakery and 10/36 supermarket. This complete-case comparison covers intermittent bakery demand and excludes sparsely recorded series.

## Chronological forecast accuracy

Values are MAE / RMSE / WAPE % / signed mean bias, first window → second window.

| Fixture | Model | Earlier window | Later window |
| --- | --- | --- | --- |
| retail | naive | 3.36 / 4.23 / 32.47 / -1.00 | 4.83 / 5.84 / 43.03 / -1.57 |
| retail | seasonal naive | 2.52 / 3.16 / 24.41 / -0.03 | 3.07 / 3.95 / 27.30 / -0.40 |
| retail | moving average | 2.87 / 3.47 / 27.82 / -0.04 | 3.75 / 4.60 / 33.35 / -0.79 |
| retail | ses | 3.03 / 3.59 / 29.27 / 0.11 | 3.31 / 4.09 / 29.47 / -0.78 |
| retail | holt winters | 1.97 / 2.50 / 19.03 / -0.20 | 2.58 / 3.44 / 23.00 / -0.55 |
| retail | sba | 3.02 / 3.78 / 29.18 / -1.08 | 3.92 / 4.87 / 34.92 / -1.90 |
| retail | tsb | 3.03 / 3.62 / 29.28 / -0.05 | 3.78 / 4.64 / 33.68 / -0.86 |
| retail | validation selected | 1.97 / 2.50 / 19.03 / -0.20 | 2.58 / 3.44 / 23.00 / -0.55 |
| bakery | naive | 6.93 / 10.25 / 124.18 / 2.25 | 5.54 / 8.32 / 94.86 / -0.26 |
| bakery | seasonal naive | 5.56 / 8.54 / 99.55 / 0.19 | 5.69 / 8.94 / 97.43 / 0.03 |
| bakery | moving average | 5.14 / 6.15 / 92.14 / 0.27 | 5.44 / 6.63 / 93.12 / 0.20 |
| bakery | ses | 4.87 / 5.77 / 87.30 / 0.25 | 5.20 / 6.38 / 89.07 / -0.05 |
| bakery | holt winters | 5.26 / 6.65 / 94.26 / 0.41 | 5.20 / 6.52 / 89.02 / 0.16 |
| bakery | sba | 4.78 / 5.76 / 85.70 / -0.32 | 5.05 / 6.42 / 86.52 / -0.61 |
| bakery | tsb | 4.94 / 5.83 / 88.43 / 0.29 | 5.24 / 6.41 / 89.68 / -0.01 |
| bakery | validation selected | 4.90 / 6.28 / 87.84 / 0.14 | 5.05 / 6.46 / 86.48 / -0.04 |
| supermarket | naive | 3.15 / 4.20 / 30.95 / -1.13 | 4.39 / 5.61 / 39.90 / -1.83 |
| supermarket | seasonal naive | 2.20 / 2.89 / 21.61 / 0.00 | 2.65 / 3.61 / 24.08 / -0.39 |
| supermarket | moving average | 2.58 / 3.32 / 25.42 / -0.07 | 3.28 / 4.24 / 29.86 / -0.86 |
| supermarket | ses | 2.70 / 3.40 / 26.59 / 0.14 | 2.99 / 3.86 / 27.19 / -0.69 |
| supermarket | holt winters | 1.72 / 2.32 / 16.97 / -0.23 | 2.19 / 3.16 / 19.88 / -0.71 |
| supermarket | sba | 2.67 / 3.61 / 26.25 / -1.07 | 3.52 / 4.62 / 32.06 / -1.89 |
| supermarket | tsb | 2.68 / 3.43 / 26.41 / -0.05 | 3.39 / 4.34 / 30.82 / -0.87 |
| supermarket | validation selected | 1.78 / 2.39 / 17.49 / -0.27 | 2.28 / 3.24 / 20.75 / -0.67 |

## Inventory sensitivities

Each row changes one assumption from the same Step 8 policy. Cells show earlier window → later window. Purchasing, holding and average working capital are INR. Some verified solver incumbents can vary with hardware and time limits.

| Fixture | Policy | Fill % | Stockout series-days | Purchasing | Holding | Working capital |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| retail | step8 policy | 74.2 → 68.2 | 27 → 30 | 17975 → 17925 | 37.9 → 43.1 | 2308.5 → 2622.5 |
| retail | validation selected | 74.2 → 68.2 | 26 → 29 | 18000 → 17975 | 38.9 → 45.4 | 2366.5 → 2763.8 |
| retail | more opening stock | 82.8 → 76.7 | 20 → 23 | 17925 → 17975 | 45.9 → 48.8 | 2791.3 → 2970.5 |
| retail | faster supplier | 73.7 → 68.2 | 28 → 29 | 18000 → 18000 | 40.4 → 37.2 | 2454.8 → 2263.7 |
| retail | unplanned supplier delay | 73.7 → 68.2 | 25 → 30 | 17975 → 17975 | 37.8 → 36.4 | 2296.8 → 2215.0 |
| retail | larger shared budget | 97.6 → 93.0 | 3 → 8 | 26925 → 26925 | 57.6 → 65.8 | 3502.0 → 4000.0 |
| retail | larger buffer | 73.7 → 67.8 | 27 → 28 | 17925 → 17925 | 44.7 → 49.2 | 2721.3 → 2994.5 |
| retail | higher nominal service | 74.2 → 68.2 | 27 → 30 | 17975 → 17925 | 37.9 → 43.1 | 2308.5 → 2622.5 |
| retail | recorded sales only | 73.7 → 68.7 | 27 → 30 | 17975 → 18000 | 34.4 → 36.3 | 2092.8 → 2209.8 |
| retail | omit post window orders | 74.2 → 68.2 | 27 → 30 | 17975 → 17925 | 37.9 → 43.1 | 2308.5 → 2622.5 |
| bakery | step8 policy | 97.2 → 95.9 | 5 → 6 | 23975 → 24000 | 92.6 → 63.7 | 5636.2 → 3873.5 |
| bakery | validation selected | 98.8 → 96.6 | 2 → 4 | 24000 → 24000 | 92.0 → 65.7 | 5596.2 → 3998.7 |
| bakery | more opening stock | 99.7 → 99.1 | 1 → 2 | 24000 → 24000 | 104.9 → 87.7 | 6380.2 → 5335.7 |
| bakery | faster supplier | 99.0 → 96.1 | 3 → 4 | 24000 → 24000 | 100.0 → 75.4 | 6081.5 → 4586.0 |
| bakery | unplanned supplier delay | 88.4 → 85.0 | 11 → 9 | 24000 → 23975 | 81.5 → 59.6 | 4959.5 → 3623.7 |
| bakery | larger shared budget | 97.2 → 98.4 | 5 → 3 | 29625 → 32550 | 92.6 → 74.6 | 5636.2 → 4540.7 |
| bakery | larger buffer | 97.6 → 99.0 | 3 → 1 | 23975 → 23950 | 115.1 → 81.0 | 6999.5 → 4928.2 |
| bakery | higher nominal service | 97.2 → 95.9 | 5 → 6 | 23975 → 24000 | 92.6 → 63.7 | 5636.2 → 3873.5 |
| bakery | recorded sales only | 97.2 → 95.6 | 5 → 5 | 23975 → 24000 | 90.5 → 63.7 | 5507.8 → 3872.3 |
| bakery | omit post window orders | 97.2 → 95.9 | 5 → 6 | 23050 → 24000 | 92.6 → 63.7 | 5636.2 → 3873.5 |
| supermarket | step8 policy | 74.4 → 69.1 | 81 → 86 | 59975 → 60000 | 155.5 → 174.8 | 9458.7 → 10632.3 |
| supermarket | validation selected | 74.6 → 69.1 | 79 → 86 | 60000 → 60000 | 159.1 → 180.9 | 9676.8 → 11005.5 |
| supermarket | more opening stock | 82.5 → 76.6 | 61 → 67 | 59950 → 60000 | 207.2 → 213.8 | 12604.8 → 13009.0 |
| supermarket | faster supplier | 73.8 → 68.4 | 82 → 87 | 60000 → 59975 | 162.4 → 150.2 | 9882.3 → 9137.8 |
| supermarket | unplanned supplier delay | 73.3 → 68.5 | 76 → 87 | 59950 → 60000 | 152.9 → 150.8 | 9301.3 → 9173.7 |
| supermarket | larger shared budget | 97.4 → 92.7 | 10 → 22 | 89950 → 89950 | 218.8 → 245.3 | 13308.3 → 14922.7 |
| supermarket | larger buffer | 74.6 → 69.0 | 74 → 81 | 60000 → 60000 | 179.4 → 195.8 | 10911.7 → 11910.7 |
| supermarket | higher nominal service | 74.4 → 69.1 | 81 → 86 | 59975 → 60000 | 155.5 → 174.8 | 9458.7 → 10632.3 |
| supermarket | recorded sales only | 74.3 → 68.8 | 81 → 89 | 60000 → 60000 | 142.5 → 146.6 | 8670.5 → 8916.3 |
| supermarket | omit post window orders | 74.4 → 69.1 | 81 → 86 | 59975 → 60000 | 155.5 → 174.8 | 9458.7 → 10632.3 |

The reference keeps the Step 8 cost, stock and order assumptions. Sensitivities double opening stock from 30 to 60 units, shorten known lead time from three to one day, delay actual arrivals by two days, raise pooled budget by 50%, double manual safety stock from 10 to 20, raise nominal service from 95% to 99%, censor observed demand to fulfilled sales, or skip orders whose planned arrival falls outside the experiment.

The inspected Step 8 end period had a late demand increase and spent the full retail and supermarket budgets. Earlier windows gave higher reference fill. Extra budget was the largest lever, but added acquisition cost and working capital. Changing nominal service with fixed manual safety stock had no effect. Faster supply can change order sizing and spend timing, so faster arrivals alone did not consistently improve fill under the same cap. Counting omitted post-window orders changes purchasing commitments and leaves in-window service unchanged in these sensitivities. These outcomes justify retaining the existing model defaults and making budget and buffer constraints explicit to planners.

For the exact Step 8 replay, even a perfect forecast could serve at most 810 of 1,185 retail units (68.4%) or 2,430 of 3,825 supermarket units (63.5%). These are optimistic ceilings computed as starting units plus the entire budget divided by the cheapest unit cost, before honoring item mix, pack sizes or arrival times. Step 8 held planned and actual lead time equal, so supplier lateness was not a cause in that run.
