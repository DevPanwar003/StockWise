"""Read-only transfer allocation over exact, shared-date stock projections."""
from dataclasses import dataclass
from math import floor, fsum

from .inventory_timeline import valid_units, simulate_inventory


@dataclass
class TransferSite:
    stock: float
    forecast: list
    receipts: dict
    reserve: float

    def timeline(self, *, remove=0, arrival=None, quantity=0):
        return simulate_inventory(self.stock - remove, self.forecast, receipts=self.receipts,
                                  order_day=arrival, order=quantity)

    def complete(self):
        return bool(self.forecast) and valid_units(self.reserve) and len(self.timeline()) == len(self.forecast)


def summarize(timeline, reserve):
    return fsum(day.unmet for day in timeline), max(0., reserve - timeline[-1].ending)


def advise(sites, routes, *, budget=None):
    # Classify before allocation to prohibit chains and cycles. A donor can dispatch only
    # existing on-hand, and can never fall below its reserve on any projected day.
    ready = {store: site for store, site in sites.items() if site.complete()}
    donor_budget = {}
    timelines = {}
    for store, site in ready.items():
        timeline = site.timeline()
        timelines[store] = timeline
        if not any(day.unmet for day in timeline):
            excess = min(site.stock - site.reserve, *(day.ending - site.reserve for day in timeline))
            if excess >= 1:
                donor_budget[store] = floor(excess)
    recipients = {store for store, timeline in timelines.items() if store not in donor_budget
                  and any(summarize(timeline, ready[store].reserve))}
    balances = {store: TransferSite(site.stock, site.forecast, dict(site.receipts), site.reserve)
                for store, site in ready.items()}
    result = []
    remaining = list(routes)
    while remaining:
        viable = []
        for route in remaining:
            donor, target = route.donor, route.recipient
            if donor not in donor_budget or target not in recipients:
                continue
            source, recipient = balances[donor], balances[target]
            if route.transit_days > len(recipient.forecast):
                continue
            before = recipient.timeline()
            unmet, reserve_gap = summarize(before, recipient.reserve)
            maximum = min(donor_budget[donor], route.capacity)
            if budget is not None:
                if route.transfer_unit_cost is None:
                    continue
                if route.transfer_unit_cost > 0:
                    maximum = min(maximum, int(budget // route.transfer_unit_cost))
            if maximum < route.minimum:
                continue

            def project(quantity):
                projected = recipient.timeline(arrival=route.transit_days, quantity=quantity)
                if len(projected) != len(before):
                    return None
                losses, gap = summarize(projected, recipient.reserve)
                return (max(0., unmet - losses), max(0., reserve_gap - gap), projected)

            best = project(maximum)
            if best is None or best[:2] == (0, 0):
                continue
            # Find the smallest permitted shipment with the same unmet-demand and reserve improvement.
            lower, upper = route.minimum, maximum
            while lower < upper:
                midpoint = (lower + upper) // 2
                trial = project(midpoint)
                if trial is not None and all(a >= b - 1e-9 for a, b in zip(trial[:2], best[:2])):
                    upper = midpoint
                else:
                    lower = midpoint + 1
            quantity = lower
            impact = project(quantity)
            cost = quantity * route.transfer_unit_cost if route.transfer_unit_cost is not None else None
            purchase = (recipient.timeline(arrival=route.purchase_days, quantity=quantity)
                        if route.purchase_days is not None and route.purchase_days <= len(recipient.forecast) else None)
            comparable = purchase is not None and len(purchase) == len(before)
            purchase_cost = quantity * route.purchase_unit_cost if comparable and route.purchase_unit_cost is not None else None
            purchase_outcome = summarize(purchase, recipient.reserve) if comparable else (None, None)
            transfer_outcome = summarize(impact[2], recipient.reserve)
            if (cost is not None and purchase_cost is not None and purchase_cost < cost
                    and all(a <= b + 1e-9 for a, b in zip(purchase_outcome, transfer_outcome))):
                continue
            viable.append(((-impact[0], -impact[1], route.transit_days, cost is None,
                            cost if cost is not None else 0, donor, target), route, quantity, impact, source, recipient,
                           cost, purchase_cost, purchase_outcome, transfer_outcome))
        if not viable:
            break
        (_, route, quantity, impact, donor, recipient, transfer_cost, purchase_cost,
         (purchase_unmet, purchase_reserve_gap), (transfer_unmet, transfer_reserve_gap)) = min(viable, key=lambda choice: choice[0])
        remaining.remove(route)
        unmet, _ = summarize(recipient.timeline(), recipient.reserve)
        savings = (purchase_cost - transfer_cost if purchase_cost is not None and transfer_cost is not None
                   and purchase_unmet >= transfer_unmet - 1e-9 and purchase_reserve_gap >= transfer_reserve_gap - 1e-9 else None)
        result.append({"donor": route.donor, "recipient": route.recipient, "quantity": quantity,
                       "transit_days": route.transit_days, "purchase_days": route.purchase_days,
                       "donor_after_dispatch": donor.stock - quantity,
                       "donor_minimum_balance": min(day.ending for day in donor.timeline(remove=quantity)),
                       "donor_reserve": donor.reserve, "recipient_unmet_before": unmet,
                       "recipient_unmet_after": transfer_unmet, "unmet_reduction": impact[0],
                       "reserve_gap_reduction": impact[1], "purchase_unmet": purchase_unmet,
                       "transfer_cost": transfer_cost, "purchase_cost": purchase_cost, "estimated_savings": savings})
        if budget is not None:
            budget -= transfer_cost
        donor.stock -= quantity
        donor_budget[route.donor] -= quantity
        recipient.receipts[route.transit_days] = recipient.receipts.get(route.transit_days, 0) + quantity
    return result
