"""Compare explicit supplier quotes for an identical, exact-series order quantity."""
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

from .inventory_classification import Identifier
from .replenishment import ORDER_LIMIT, money_cents, supplier_order_bounds
from .replenishment_api import ItemSettings, numeric_input

CurrencyCode = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z]{3}$")]
QuoteName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
QuotedDays = Annotated[int, Field(ge=1, le=365)]


class SupplierQuote(BaseModel):
    supplier: QuoteName
    terms: ItemSettings
    quoted_lead_days: QuotedDays | None = None

    validate_days = field_validator("quoted_lead_days", mode="before")(numeric_input)

    @model_validator(mode="after")
    def quote_only(self):
        accepted = {"product", "store", "unit_cost", "minimum_order", "pack_size", "max_order"}
        if self.terms.model_fields_set - accepted:
            raise ValueError("Supplier comparisons accept quote terms only.")
        return self


class SupplierComparison(BaseModel):
    version: int = Field(ge=1)
    product: Identifier
    store: Identifier | None = None
    category: Identifier | None = None
    currency: CurrencyCode
    quantity: int = Field(ge=1, le=ORDER_LIMIT)
    required_days: QuotedDays | None = None
    quotes: list[SupplierQuote] = Field(min_length=1, max_length=10)

    validate_numbers = field_validator("quantity", "required_days", mode="before")(numeric_input)

    @model_validator(mode="after")
    def exact_quotes(self):
        names = {quote.supplier.casefold() for quote in self.quotes}
        if len(names) != len(self.quotes):
            raise ValueError("Enter one quote per supplier name.")
        if any((quote.terms.product, quote.terms.store) != (self.product, self.store) for quote in self.quotes):
            raise ValueError("Every quote must use the same exact product and store.")
        return self


def compare_quotes(body: SupplierComparison):
    rows = []
    for quote in body.quotes:
        terms = quote.terms
        pack = terms.pack_size or 1
        lower, upper = supplier_order_bounds(pack, terms.minimum_order, terms.max_order)
        quantity_ok = lower <= body.quantity <= upper and body.quantity % pack == 0
        cost = money_cents(terms.unit_cost) if terms.unit_cost is not None else None
        lead = quote.quoted_lead_days
        timing_ok = body.required_days is None or (lead is not None and lead <= body.required_days)
        risks = []
        if not quantity_ok:
            risks.append("The requested quantity conflicts with the quoted pack, minimum or maximum.")
        if cost is None:
            risks.append("No quoted unit cost was entered.")
        if lead is None:
            risks.append("Quoted lead time is unknown.")
        elif not timing_ok:
            risks.append("Quoted lead time exceeds the required delivery window.")
        rows.append({"supplier": quote.supplier, "unit_cost_cents": cost,
                     "order_cost_cents": body.quantity * cost if cost is not None and quantity_ok else None,
                     "quoted_lead_days": lead, "pack": pack, "minimum": terms.minimum_order,
                     "maximum": terms.max_order, "quantity_feasible": quantity_ok,
                     "comparable": quantity_ok and timing_ok and cost is not None, "risks": risks})

    ranked = sorted((row for row in rows if row["comparable"]),
                    key=lambda row: (row["order_cost_cents"], row["supplier"].casefold()))
    minimum = ranked[0]["order_cost_cents"] if ranked else None
    lowest = [row["supplier"] for row in ranked if row["order_cost_cents"] == minimum] if len(ranked) >= 2 else []
    return {"rows": rows, "quantity": body.quantity, "currency": body.currency, "lowest_quoted_suppliers": lowest,
            "comparable_quotes": len(ranked), "cost_source": "user_entered_supplier_quotes",
            "actual_purchase_cost": {"status": "unavailable", "reason": "The workspace has no invoice or purchase transaction history."},
            "delivery": {"status": "unavailable", "completed_deliveries": None, "on_time_rate": None, "lead_time_std_days": None,
                         "reason": "The workspace does not record supplier-linked orders, promised dates and actual receipts. Snapshot inbound is scheduled evidence."},
            "recommendation": ("Confirm price, currency, fees, availability and delivery terms for the lowest comparable quote before ordering."
                               if lowest else "At least two comparable quotes are required to identify the lowest quoted cost. Check missing terms or request a revised quote.")}
