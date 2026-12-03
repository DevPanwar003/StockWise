"""Observed UTC-calendar delivery milestones for the issued-line cohort."""
from dataclasses import dataclass, field
from datetime import date
from statistics import fmean, median, stdev


@dataclass
class LeadTime:
    samples: list[tuple[int, date]] = field(default_factory=list)
    right_censored: int = 0
    cancelled_before_milestone: int = 0

    def record(self, milestone, issued, cancelled):
        if milestone is not None:
            self.samples.append(((milestone - issued).days, milestone))
        elif cancelled is not None:
            self.cancelled_before_milestone += 1
        else:
            self.right_censored += 1

    def summarize(self, end, minimum, invalid):
        values = sorted(days for days, _ in self.samples)
        count = len(values)
        latest = max((day for _, day in self.samples), default=None)
        status = "invalid_evidence" if invalid else "available" if count >= minimum else "insufficient_evidence"
        available = status == "available"
        # Empirical nearest rank; the integer form avoids floating point rank drift.
        return {"status": status, "sample_count": count, "minimum_samples": minimum,
                "right_censored": self.right_censored,
                "cancelled_before_milestone": self.cancelled_before_milestone,
                "invalid_lines": invalid, "latest_milestone_date": latest,
                "evidence_age_days": (end - latest).days if latest is not None else None,
                "mean_days": fmean(values) if available else None,
                "median_days": median(values) if available else None,
                "std_days": stdev(values) if available and count > 1 else None,
                "p90_days": values[(90 * count + 99) // 100 - 1] if available else None,
                "p95_days": values[(95 * count + 99) // 100 - 1] if available else None}


@dataclass
class DeliveryMilestones:
    first: LeadTime = field(default_factory=LeadTime)
    full: LeadTime = field(default_factory=LeadTime)
    invalid: int = 0

    def record(self, quantity, issued, cancelled, receipts, end):
        if (quantity <= 0 or any(units < 0 or not issued <= day <= end or
                                 (cancelled is not None and day > cancelled) for day, units in receipts)
                or sum(units for _, units in receipts) > quantity):
            self.invalid += 1
            return
        first = full = None
        accepted = 0
        for day, units in sorted(receipts):
            if units == 0:
                continue
            first = first or day
            accepted += units
            if accepted == quantity:
                full = day
                break
        self.first.record(first, issued, cancelled)
        self.full.record(full, issued, cancelled)

    def summarize(self, end, minimum):
        return {"as_of": end, "first_receipt": self.first.summarize(end, minimum, self.invalid),
                "full_fulfillment": self.full.summarize(end, minimum, self.invalid)}
