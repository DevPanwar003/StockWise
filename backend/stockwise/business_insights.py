"""Deterministic business findings with inspectable thresholds and evidence."""
import math
from collections import defaultdict
from statistics import fmean, pstdev
from datetime import date

from .demand import Filters, SalesIndex, Totals, outliers
from .statistical import paired_test

WINDOW = 28
MIN_COMPARABLE = 21
CHANGE_THRESHOLD = .15
MIN_VOLATILITY_DAYS = 14
VOLATILITY_THRESHOLD = .5


def finding(key, title, observation, rule, limitations, evidence):
    return dict(key=key, title=title, observation=observation, rule=rule, limitations=limitations, evidence=evidence)


def evidence(**values):
    return [{"label": key.replace("_", " ").capitalize(), "value": value} for key, value in values.items()]


def relative_change(previous, current):
    if previous <= 0:
        return None
    change = (current - previous) / previous
    return change if math.isfinite(change) else None


def demand_findings(daily, end):
    values = sorted(total.units for total in daily.values())
    recent_start = date.fromordinal(max(1, end.toordinal() - WINDOW + 1))
    previous_start = date.fromordinal(max(1, recent_start.toordinal() - WINDOW))
    recent = [total.units for day, total in daily.items() if recent_start <= day <= end]
    earlier = [total.units for day, total in daily.items() if previous_start <= day < recent_start]
    results = []
    if len(recent) >= MIN_COMPARABLE and len(earlier) >= MIN_COMPARABLE:
        baseline, current = fmean(earlier), fmean(recent)
        delta = relative_change(baseline, current)
        if delta is not None and abs(delta) >= CHANGE_THRESHOLD:
            results.append(finding(
                "demand-change", "Increasing demand" if delta > 0 else "Decreasing demand",
                f"Observed daily units {'rose' if delta > 0 else 'fell'} by {abs(delta):.1%} versus the previous 28-calendar-day window.",
                "Flag a change of at least 15% in mean observed daily units, with at least 21 observed days in each 28-day window.",
                "Missing days are excluded. Assortment, stock availability, promotions, and seasonal effects can change this comparison. No cause is established.",
                evidence(previous_units_per_day=baseline, recent_units_per_day=current, previous_days=len(earlier),
                         recent_days=len(recent), recent_window_start=recent_start.isoformat(), window_end=end.isoformat()),
            ))
    if len(values) >= MIN_VOLATILITY_DAYS:
        mean = fmean(values)
        deviation = pstdev(values)
        if mean > 0 and deviation / mean >= VOLATILITY_THRESHOLD:
            results.append(finding(
                "volatility", "High observed volatility",
                f"Daily standard deviation was {deviation / mean:.1%} of mean daily units.",
                "Flag a population coefficient of variation of at least 0.50 across at least 14 observed days.",
                "This is a descriptive planning threshold. Trends and promotions can increase this statistic. Missing days are excluded.",
                evidence(days=len(values), mean_daily_units=mean, standard_deviation=deviation,
                         coefficient_of_variation=deviation / mean),
            ))
        unusual = outliers(daily, values)
        if unusual["count"]:
            results.append(finding(
                "outliers", "Unusual daily sales",
                f"{unusual['count']} observed daily totals fell outside the interquartile-range fences.",
                "With at least 14 observed days, flag values outside Q1 − 1.5×IQR and Q3 + 1.5×IQR.",
                "These dates warrant inspection. A genuine event can produce an unusual value. The rule neither identifies a cause nor removes records.",
                evidence(lower_fence=unusual["lower"], upper_fence=unusual["upper"],
                         examples=", ".join(f"{item['date']}: {item['units']:,.2f} units" for item in unusual["examples"][:3])),
            ))
    return results


def promotion_finding(promotion_days, store_mapped):
    pairs = defaultdict(lambda: ([], []))
    for (product, store, _), (units, flag) in promotion_days.items():
        if flag is not None and (store is not None or not store_mapped):
            pairs[(product, store)][int(flag)].append(units)
    matched = [(regular, promoted) for regular, promoted in pairs.values() if len(regular) >= 7 and len(promoted) >= 7]
    if not matched:
        return None
    before = fmean(fmean(regular) for regular, _ in matched)
    after = fmean(fmean(promoted) for _, promoted in matched)
    change = relative_change(before, after)
    if change is None or abs(change) < .10:
        return None
    test = paired_test([fmean(promoted) - fmean(regular) for regular, promoted in matched])
    measures = evidence(matched_series=len(matched), non_promoted_days=sum(len(group[0]) for group in matched),
                        promoted_days=sum(len(group[1]) for group in matched),
                        non_promoted_units_per_day=before, promoted_units_per_day=after,
                        mean_paired_difference=test["mean"])
    if test["p"] is not None:
        measures.extend(evidence(exploratory_test=test["test"], two_sided_p_value=test["p"]))
    return finding(
        "promotion", "Promotion-associated sales difference",
        f"Wholly promoted days averaged {abs(change):.1%} {'more' if after > before else 'fewer'} units in the matched comparison.",
        "Compare equal-weighted product/store series with at least seven fully observed days per promotion status. Flag an absolute difference of at least 10%. Mixed and incomplete statuses are excluded.",
        "The contrast is observational. Price, inventory availability, timing, and shared stores or dates can affect results. Any hypothesis test is exploratory.",
        measures,
    )


def store_finding(stores):
    if len(stores) < 2:
        return None
    first, second = sorted(stores, key=lambda store: (-len(stores[store]), store))[:2]
    common = sorted(stores[first].keys() & stores[second].keys())
    if len(common) < 14:
        return None
    rates = {store: fmean(stores[store][day] for day in common) for store in (first, second)}
    higher, lower = sorted(rates, key=lambda store: (-rates[store], store))
    difference = rates[higher] - rates[lower]
    if difference <= 0 or (rates[lower] > 0 and difference / rates[lower] < .10):
        return None
    return finding(
        "stores", "Store volume difference",
        f"{higher[:160]} recorded more units per observed day than {lower[:160]} on dates shared by both stores.",
        "Compare the two stores with most observed days on at least 14 common dates. Flag an observed difference of at least 10%, or positive volume versus zero.",
        "This comparison describes volume. Assortment breadth, store size, and availability can differ. It does not measure causal store performance.",
        evidence(higher_store=higher, lower_store=lower, shared_days=len(common), higher_mean_daily_units=rates[higher],
                 lower_mean_daily_units=rates[lower], mean_daily_difference=difference),
    )


def business_report(index: SalesIndex, filters: Filters, end: date, mapping: dict) -> dict:
    demand = defaultdict(Totals)
    stores = defaultdict(lambda: defaultdict(float))
    promotions = {}
    products = set()
    records = 0
    for row in index.matching(filters):
        records += 1
        demand[row.day].collect(row)
        products.add(row.product)
        if row.store is not None:
            stores[row.store][row.day] += row.units
        if "promotion" in mapping:
            key = row.product, row.store, row.day
            if key not in promotions:
                promotions[key] = (row.units, row.promotion)
            else:
                units, flag = promotions[key]
                promotions[key] = (units + row.units, flag if flag == row.promotion else None)
    results = demand_findings(demand, end)
    promotion = promotion_finding(promotions, "store_id" in mapping) if promotions else None
    stores_result = store_finding(stores)
    results.extend(item for item in [promotion, stores_result] if item is not None)
    return {
        "summary": {"units": sum(item.units for item in demand.values()), "days": len(demand),
                    "mean": fmean(item.units for item in demand.values()) if demand else None,
                    "records": records, "products": len(products), "stores": len(stores)},
        "findings": results,
    }


def risk_finding(result, as_of, model):
    if result["risk"] not in {"stockout", "overstock"}:
        return None
    stockout = result["risk"] == "stockout"
    return finding(
        "inventory", "Projected stockout risk" if stockout else "Projected overstock",
        result["risk_reason"],
        "Inventory Risk policy with a 7-day supplier lead time and 95% planning service target. An observed on-hand count is required.",
        "This finding uses saved forecasts and historical inventory. Lead time and service level are planning assumptions, and inbound orders are excluded.",
        evidence(assessment_date=as_of, model=model["name"], stock=result["stock"]["units"],
                 lead_time_demand=result["lead_time_demand"], forecast_30_days=result["forecast_demand"],
                 projected_stockout=result["stockout_date"], overstock_threshold=result["overstock_threshold"]),
    )



