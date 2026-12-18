# Step 8 synthetic pilot simulation

Run `python -B -m scripts.pilot_simulation` from `backend` using the installed project environment. The script reads the existing synthetic fixture generator and creates no production records.

For each fixture the replay samples P001–P003 in every store. It uses a complete chronological 30-day holdout and starts both policies at 30 units per series with no orders in transit. The synthetic quantity is treated as attempted demand and becomes observable after each day. In a live shop, unrecorded lost demand would be unavailable. StockWise uses a seven-day seasonal-naive forecast, the existing product policy and one shared allocation. The baseline uses a trailing seven-day mean, a lead-time reorder trigger and a lead-plus-review order-up-to quantity. It consumes the shared budget in stable product/store order.

Both policies review weekly, receive orders after three days, order in packs of five, and use a ten-unit safety buffer. Unit acquisition costs are INR 25, 30, and 35. The 30-day budget is INR 6,000 per series, pooled by business. Purchases are charged at commitment, including orders arriving after day 30. Holding cost is 20% annually on daily closing stock at acquisition cost, divided by 365. Working capital is the mean value of closing stock and excludes outstanding orders. Excess is mean daily units above the trailing seven-day demand plus buffer. Stockouts count series-days with unmet demand. The final week is two days.

Results below list baseline → StockWise. Fill rates are demand-weighted within the period. Amounts are INR. The replay omits revenue, margin, taxes, payments, and operating costs other than holding. These are simulated planning outcomes.

| Fixture | Days | Stockout series-days | Fill | Mean excess units | Holding | Purchasing | Mean working capital |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| retail | 1–7 | 3 → 3 | 90.7 → 90.7% | 0.1 → 0.1 | 14.62 → 13.80 | 9200.00 → 8825.00 | 3812.14 → 3597.86 |
| retail | 8–14 | 4 → 1 | 77.5 → 96.7% | 3.7 → 0.0 | 14.88 → 16.65 | 7175.00 → 9175.00 | 3880.00 → 4340.71 |
| retail | 15–21 | 6 → 8 | 77.3 → 61.0% | 0.0 → 0.0 | 8.81 → 4.89 | 1625.00 → 0.00 | 2297.86 → 1275.71 |
| retail | 22–28 | 21 → 21 | 0.0 → 0.0% | 0.0 → 0.0 | 0.00 → 0.00 | 0.00 → 0.00 | 0.00 → 0.00 |
| retail | 29–30 | 6 → 6 | 0.0 → 0.0% | 0.0 → 0.0 | 0.00 → 0.00 | 0.00 → 0.00 | 0.00 → 0.00 |
| bakery | 1–7 | 3 → 2 | 82.2 → 95.2% | 1.3 → 15.1 | 7.91 → 11.22 | 2550.00 → 4300.00 | 2061.43 → 2925.71 |
| bakery | 8–14 | 3 → 2 | 80.6 → 97.7% | 26.0 → 21.4 | 11.87 → 13.18 | 5400.00 → 4475.00 | 3093.57 → 3437.14 |
| bakery | 15–21 | 2 → 0 | 90.1 → 100.0% | 23.1 → 3.6 | 12.21 → 12.06 | 1925.00 → 2950.00 | 3182.14 → 3143.57 |
| bakery | 22–28 | 4 → 0 | 68.7 → 100.0% | 11.0 → 0.0 | 10.96 → 10.19 | 3450.00 → 4025.00 | 2858.57 → 2655.71 |
| bakery | 29–30 | 0 → 0 | 100.0 → 100.0% | 0.0 → 0.0 | 2.58 → 2.09 | 3350.00 → 2250.00 | 2355.00 → 1910.00 |
| supermarket | 1–7 | 12 → 12 | 87.1 → 87.1% | 0.7 → 0.1 | 47.47 → 41.72 | 30450.00 → 27825.00 | 12375.71 → 10875.71 |
| supermarket | 8–14 | 12 → 5 | 82.4 → 95.4% | 7.0 → 0.6 | 47.70 → 46.13 | 21425.00 → 26175.00 | 12435.00 → 12025.71 |
| supermarket | 15–21 | 26 → 34 | 58.9 → 49.2% | 0.0 → 0.0 | 21.86 → 10.19 | 2125.00 → 0.00 | 5699.29 → 2657.14 |
| supermarket | 22–28 | 63 → 63 | 1.9 → 0.0% | 0.0 → 0.0 | 0.00 → 0.00 | 0.00 → 0.00 | 0.00 → 0.00 |
| supermarket | 29–30 | 18 → 18 | 0.0 → 0.0% | 0.0 → 0.0 | 0.00 → 0.00 | 0.00 → 0.00 | 0.00 → 0.00 |

Command Center still bounds detailed recommendations at 20 series. Replenishment computes one plan for up to 100 matching series, then the browser displays 20 rows at a time. Every page shares the same calculation, budget, edits, and export. A 600-series portfolio must be scoped before submitting purchase plans. Separate scopes require explicitly allocated budget envelopes.
