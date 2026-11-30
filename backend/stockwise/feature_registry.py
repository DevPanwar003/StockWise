"""Feature definitions shared by the generator, availability report and Studio."""
from dataclasses import dataclass
from typing import Literal

Group = Literal["temporal", "history", "business"]
LAGS = (1, 7, 14, 28)
MEAN_WINDOWS = (7, 14, 28)
STD_WINDOWS = (7, 28)


@dataclass(frozen=True, slots=True)
class Feature:
    key: str
    label: str
    group: Group
    description: str
    source: str | None = None


REGISTRY = (
    Feature("day", "Day of month", "temporal", "Calendar day of the target date, from 1 to 31."),
    Feature("day_of_week", "Day of week", "temporal", "ISO weekday of the target date, Monday = 1."),
    Feature("week_of_year", "ISO week", "temporal", "ISO week number of the target date."),
    Feature("iso_week_year", "ISO week-year", "temporal", "Year associated with the ISO week, which can differ from the calendar year."),
    Feature("month", "Month", "temporal", "Calendar month of the target date."),
    Feature("quarter", "Quarter", "temporal", "Calendar quarter of the target date."),
    Feature("is_weekend", "Weekend", "temporal", "True for Saturday and Sunday."),
    Feature("is_holiday", "Holiday", "temporal", "True or false inside the coverage of the configured known-ahead calendar.", "holiday_calendar"),
    Feature("weekly_sin", "Weekly sine", "temporal", "Sine encoding of the seven-day calendar cycle."),
    Feature("weekly_cos", "Weekly cosine", "temporal", "Cosine encoding of the seven-day calendar cycle."),
    Feature("annual_sin", "Annual sine", "temporal", "Sine encoding of the target date’s position in its 365- or 366-day year."),
    Feature("annual_cos", "Annual cosine", "temporal", "Cosine encoding of the target date’s position in its 365- or 366-day year."),
    *(Feature(f"lag_{lag}", f"Lag {lag}", "history", f"Observed units exactly {lag} calendar day(s) before the target and on or before the cutoff.") for lag in LAGS),
    *(Feature(f"rolling_mean_{n}", f"Mean {n}d", "history", f"Mean over the {n} calendar days immediately before the target. Requires all {n} observations by the cutoff.") for n in MEAN_WINDOWS),
    *(Feature(f"rolling_std_{n}", f"Std. dev. {n}d", "history", f"Population standard deviation over the {n} complete calendar days immediately before the target, ending by the cutoff.") for n in STD_WINDOWS),
    Feature("trend_slope_28", "Trend slope 28d", "history", "Ordinary least squares slope in units per day over the previous 28 complete calendar days."),
    Feature("trend_change_7", "Change vs. prior week", "history", "Mean of the previous seven days minus the seven days before those. Requires all 14 calendar days."),
    Feature("product", "Product ID", "business", "Exact product identifier of the requested series."),
    Feature("store", "Store ID", "business", "Exact store identifier of the requested series.", "store_id"),
    Feature("price_as_of", "Known unit price", "business", "Consistent unit price on the latest eligible observed day. This is historical context, not a planned future price.", "price"),
    Feature("discount_as_of", "Known discount", "business", "Consistent fractional discount from 0 through 1 on the latest eligible observed day.", "discount"),
    Feature("promotion_as_of", "Known promotion", "business", "Consistent promotion flag on the latest eligible observed day.", "promotion"),
    Feature("category_as_of", "Known category", "business", "Consistent category on the latest eligible observed day.", "category"),
)

