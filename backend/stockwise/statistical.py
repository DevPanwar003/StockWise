"""Reproducible exploratory statistics over the active normalized sales index."""
from collections import defaultdict
from statistics import fmean, median, stdev

from scipy import stats

from .demand import Filters, SalesIndex, Totals, distribution, seasonal_profile

ALPHA = .05
MIN_SIGN_PAIRS = 8


def fmt(value: float) -> str:
    return f"{value:,.2f}"


def section(key, title, question, data, method, assumptions, result, interpretation, limitations, metrics=(), **extra):
    return dict(key=key, title=title, question=question, data=data, method=method, assumptions=assumptions,
                result=result, interpretation=interpretation, limitations=limitations, metrics=metrics, **extra)


def paired_test(differences: list[float]) -> dict:
    """Select a two-sided test from the paired sample size and diagnostics."""
    n = len(differences)
    nonzero = [value for value in differences if value != 0]
    mean = fmean(differences) if n else None
    median_change = median(differences) if n else None
    scale = stdev(differences) if n >= 2 else 0
    skew = float(stats.skew(differences, bias=False)) if n >= 3 and scale and scale > max(map(abs, differences)) * 1e-12 else None
    result = dict(n=n, informative=len(nonzero), mean=mean, median=median_change, skew=skew,
                  test=None, statistic=None, p=None, interval=None, interval_label=None, effect=None, effect_label=None)
    if n >= 30 and scale and skew is not None and abs(skew) <= 2:
        test = stats.ttest_1samp(differences, 0)
        critical = float(stats.t.ppf(1 - ALPHA / 2, n - 1))
        margin = critical * scale / n**.5
        result.update(test="Paired t-test", statistic=float(test.statistic), p=float(test.pvalue),
                      interval=[mean - margin, mean + margin], interval_label="Mean difference (units/day)",
                      effect=mean / scale, effect_label="Paired Cohen’s dz")
    elif len(nonzero) >= MIN_SIGN_PAIRS:
        wins = sum(value > 0 for value in nonzero)
        test = stats.binomtest(wins, len(nonzero))
        ci = test.proportion_ci(confidence_level=1 - ALPHA, method="exact")
        result.update(test="Exact paired sign test", statistic=wins, p=float(test.pvalue),
                      interval=[float(ci.low), float(ci.high)], interval_label="Positive share among non-tied pairs",
                      effect=2 * wins / len(nonzero) - 1, effect_label="Net directional share")
    return result


def paired_section(key, title, question, data, differences, independence, limitations):
    result = paired_test(differences)
    method = result["test"]
    sign = method == "Exact paired sign test"
    hypotheses = (["H0 · Positive and negative changes are equally likely among non-tied pairs.",
                   "H1 · The probability of a positive change differs from 50%."]
                  if sign else ["H0 · The population mean paired difference is zero.",
                                "H1 · The population mean paired difference differs from zero."])
    diagnostics = f"{result['n']:,} pairs and {result['informative']:,} non-tied pairs."
    if result["skew"] is not None:
        diagnostics += f" Paired-difference skewness is {result['skew']:.2f}."
    if not method:
        summary = "Inference withheld. A t-test requires at least 30 pairs with nondegenerate, reasonably symmetric differences. The sign test requires at least eight non-tied pairs."
        hypotheses = ["H0 · There is no paired difference under the selected test.",
                      "H1 · There is a paired difference under the selected test."]
    elif sign:
        summary = "The sign test counts whether the first condition is higher within each pair. It omits exact ties and does not assume normally distributed differences. Net directional share is the positive share minus the negative share."
    else:
        summary = "The paired t-test estimates the mean of the within-pair differences. The large-pair and skewness checks support an approximate t interval. Standardized effect size expresses the mean difference relative to the spread of paired differences."
    if method:
        interpretation = ("The result meets the exploratory 5% significance threshold. " if result["p"] < ALPHA
                          else "The result does not meet the exploratory 5% significance threshold. ")
        interpretation += "Judge business relevance using the difference in units, the interval, and the number of pairs."
    else:
        interpretation = "The available pairs can describe this selection. The sample does not support the planned hypothesis test."
    if result["mean"] is not None:
        interpretation = f"The average paired difference was {fmt(result['mean'])} units per observed day. " + interpretation
    return section(
        key, title, question, data, (method + ". " + summary) if method else "Descriptive paired comparison",
        f"{diagnostics} {independence}",
        (f"Test statistic {result['statistic']:.6g} across {result['n']:,} matched pairs." if method else summary), interpretation,
        limitations + " Intervals are nominal and tests are exploratory without a multiple-testing adjustment.",
        [dict(label="Matched pairs", value=result["n"]), dict(label="Non-tied pairs", value=result["informative"]),
         dict(label="Mean difference · units/day", value=result["mean"]), dict(label="Median difference · units/day", value=result["median"])],
        hypotheses=hypotheses, inference=result,
    )


def association(x, y):
    if len(x) < 3 or min(x) == max(x) or min(y) == max(y):
        return None, None
    return float(stats.pearsonr(x, y).statistic), float(stats.spearmanr(x, y).statistic)


def analyze(index: SalesIndex, filters: Filters, mapping: dict) -> list[dict]:
    daily = defaultdict(Totals)
    categories = defaultdict(Totals)
    # Each series-day is keyed by exact product and store identifiers.
    series_days = defaultdict(lambda: [0., 0., 0, 0, 0, 0])
    records = 0
    for row in index.matching(filters):
        records += 1
        daily[row.day].collect(row)
        categories[row.category].collect(row)
        cell = series_days[(row.product, row.store, row.day)]
        cell[0] += row.units
        cell[5] += 1
        if row.price is not None:
            cell[1] += row.price
            cell[2] += 1
        if row.promotion is not None:
            cell[3] += int(row.promotion)
            cell[4] += 1
    if not records:
        return []
    promo_groups = defaultdict(lambda: ([], []))
    mixed = unknown = missing_store = 0
    priced = []
    vectors = []
    for (product, store, day), (units, price_sum, price_n, promoted, flags_n, count) in series_days.items():
        price = price_sum / price_n if price_n == count else None
        promo_share = promoted / flags_n if flags_n == count else None
        if price is not None:
            priced.append((price, units, product, store, day))
        vectors.append((units, price, promo_share))
        if promo_share is None:
            unknown += 1
        elif store is None and "store_id" in mapping:
            missing_store += 1
        elif promo_share not in (0, 1):
            mixed += 1
        else:
            promo_groups[(product, store)][int(promo_share)].append(units)
    matched = {key: pair for key, pair in promo_groups.items() if pair[0] and pair[1]}
    deltas = [fmean(promo) - fmean(regular) for regular, promo in matched.values()]
    product_count = len({key[0] for key in matched})
    store_count = len({key[1] for key in matched if key[1] is not None})
    promo = paired_section(
        "promotion", "Promotion vs. non-promotion", "How did observed sales differ on promoted days?",
        (f"{len(series_days):,} product–store days. {mixed:,} mixed-status and {unknown:,} incomplete-status days excluded. "
         f"{missing_store:,} days without a known store excluded when store is mapped. "
         "A pair compares mean daily units on wholly promoted and wholly non-promoted days within the same series. "
         + ("Series are matched by product and store. " if "store_id" in mapping else "Store is unmapped, so series are matched by product. ")
         + ("Promotion is unmapped." if "promotion" not in mapping else "Each matched series has equal weight.")),
        deltas, (f"Matched series span {product_count:,} distinct products and {store_count:,} recorded stores. "
                 "Inference assumes independent pairs. Repeated products, shared stores, or shared dates can make intervals too narrow."),
        "Promotion timing, price, stock availability, and other factors may confound the comparison. This observational comparison does not establish a causal effect.",
    )
    promo["metrics"].extend([
        dict(label="Non-promoted units/day", value=fmean(fmean(pair[0]) for pair in matched.values()) if matched else None),
        dict(label="Promoted units/day", value=fmean(fmean(pair[1]) for pair in matched.values()) if matched else None),
    ])
    weeks = defaultdict(lambda: ([], []))
    for day, total in daily.items():
        weeks[(day.toordinal() - 1) // 7][int(day.weekday() >= 5)].append(total.units)
    week_deltas = [fmean(weekend) - fmean(weekday) for weekday, weekend in weeks.values() if weekday and weekend]
    weekday = paired_section(
        "weekdays", "Weekday vs. weekend", "Do weekend days sell different volumes than weekdays?",
        f"{len(daily):,} observed days. Each pair compares weekend minus weekday daily averages within the same Monday-start week.",
        week_deltas, "Inference assumes approximately independent weekly differences. Adjacent weeks may share trends or seasonal shocks.",
        "Partial weeks and missing days may change the mix. The comparison does not adjust for promotions, holidays, or differences in store hours.",
    )
    ranked = sorted(categories.items(), key=lambda item: (-item[1].units, item[0] is None, item[0] or ""))
    category = section(
        "categories", "Category comparison", "Which categories account for the most recorded units?",
        f"{records:,} valid records." + (" Category is unmapped." if "category" not in mapping else f" {len(ranked):,} category groups including any missing category."),
        "Sum recorded units by category; show up to 12 groups ranked by observed units." if "category" in mapping else "Comparison needs a mapped category.",
        "Category labels are used as provided. Valid duplicate records remain in the analysis.",
        f"{len(ranked):,} groups represented." if "category" in mapping else "Category results are unavailable.",
        "Use total units to compare volume in the selected records." if "category" in mapping else "Map a category column in Data Center to enable this comparison.",
        "Totals reflect assortment size and the number of observed selling days. They do not measure normalized category performance.",
        table={"headers": ["Category", "Units", "Records"], "rows": [[name or "(Missing category)", total.units, total.records] for name, total in ranked[:12]]}
        if "category" in mapping else None,
    )
    pearson, spearman = association([row[0] for row in priced], [row[1] for row in priced])
    n = len(priced)
    stride = max(1, (n + 179) // 180)
    price = section(
        "price", "Price and demand", "How does recorded sales volume vary with observed price?",
        f"{n:,} product–store days with a valid unit price on every contributing record."
        + (" Price is unmapped." if "price" not in mapping else ""),
        "Spearman rank correlation between simple average unit price and total daily units. The scatter uses every kth chronologically ordered pair for display only.",
        "At least three paired observations and variation in both measures. Spearman describes monotonic association.",
        f"Spearman ρ = {spearman:.3f} across {n:,} paired days." if spearman is not None else "Correlation unavailable for this selection.",
        "The coefficient describes the direction and strength of the observed rank association." if spearman is not None else "More paired values or more variation is needed.",
        "Product mix, promotions, availability, and repeated observations can influence the coefficient. This is not an elasticity estimate or evidence of a causal price effect.",
        [dict(label="Paired days", value=n), dict(label="Spearman ρ", value=spearman)],
        scatter=[{"x": value, "y": units} for value, units, _, _, _ in sorted(priced, key=lambda row: row[4])[::stride]],
    )
    pairs = []
    names = ("Units", "Mean price", "Promotion share")
    for i, j in ((0, 1), (0, 2), (1, 2)):
        if (i, j) == (0, 1):
            pairs.append(["Units / Mean price", n, pearson, spearman])
            continue
        paired = [(row[i], row[j]) for row in vectors if row[i] is not None and row[j] is not None]
        r, rho = association([row[0] for row in paired], [row[1] for row in paired])
        pairs.append([f"{names[i]} / {names[j]}", len(paired), r, rho])
    correlations = section(
        "correlation", "Correlation analysis", "Which recorded measures move together?",
        f"{len(vectors):,} product–store days. Each pair of measures uses its own complete observations.",
        "Pearson r describes linear association. Spearman ρ describes monotonic rank association.",
        "Both measures must vary and have at least three paired observations. Price and promotion share require complete values within each day.",
        "Each row reports its effective sample size and both coefficients where calculable.",
        "Use agreement and differences between the coefficients to explore patterns, with sample size in view.",
        "Repeated series, confounding, and missing values limit generalization. The matrix is descriptive and reports no significance tests.",
        table={"headers": ["Measures", "Paired days", "Pearson r", "Spearman ρ"], "rows": pairs},
    )
    daily_values = sorted(total.units for total in daily.values())
    bins = distribution(daily_values)
    histogram = section(
        "distribution", "Demand distribution", "What range and concentration of daily demand was observed?",
        f"{len(daily_values):,} observed daily totals across the filtered selection.",
        "Histogram, mean, median, and observed minimum and maximum. Each observed day has equal weight.",
        "Missing days are omitted. A recorded zero is an observed value.",
        f"Daily totals range from {fmt(daily_values[0])} to {fmt(daily_values[-1])} units.",
        f"The median observed day recorded {fmt(median(daily_values))} units.",
        "The histogram depends on the selection and bin widths. It does not establish a probability distribution for future sales.",
        [dict(label="Observed days", value=len(daily_values)), dict(label="Mean units", value=fmean(daily_values)),
         dict(label="Median units", value=median(daily_values))],
        bars=[{"label": f"{fmt(row['lower'])}–{fmt(row['upper'])}", "value": row["days"]} for row in bins],
    )
    seasonal = seasonal_profile(daily)
    repeated = sum(row["year_months"] >= 2 for row in seasonal)
    seasonality = section(
        "seasonality", "Seasonality comparison", "How do observed daily sales compare across calendar months?",
        f"{len(daily):,} observed days. {repeated} calendar month(s) have data from at least two years.",
        "Average daily units within each represented year-month, then average those means by calendar month with equal weight.",
        "The comparison uses observed days and gives one contribution per represented year-month. Unobserved months stay blank.",
        f"{repeated} of 12 calendar months support a repeated-year comparison.",
        "Compare the levels alongside the year counts. Months represented by one year describe that year only.",
        "Missing or partial months, promotions, and long-term changes can look like seasonal variation. The comparison is descriptive.",
        table={"headers": ["Month", "Observed year-months", "Mean daily units"],
               "rows": [[row["month"], row["year_months"], row["average"]] for row in seasonal]},
    )
    return [promo, weekday, category, price, correlations, histogram, seasonality]




