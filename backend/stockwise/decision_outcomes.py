"""Verify explicit purchase outcome links and compare matching quantities and costs."""
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select

from .acquisition_cost import net_posted_cost
from .db import timestamp, utc_now
from .decision_models import Decision, DecisionEvent
from .invoice_models import InvoiceReceiptAllocation, PurchaseInvoice, PurchaseInvoiceLine
from .monitoring import utc
from .outcome_models import DecisionOutcomeLink
from .purchase_invoices import currency_quantum, currency_round
from .purchase_models import PurchaseOrder, PurchaseOrderLine, PurchasingEvent
from .purchase_orders import received_by_line


def get_decision(session, identifier):
    row = session.get(Decision, identifier)
    if row is None:
        raise HTTPException(404, "Decision not found.")
    return row


def link_purchase(session, identifier, order_number, reason):
    decision = get_decision(session, identifier)
    if decision.status != "approved" or decision.kind != "purchase":
        raise HTTPException(409, "Only approved purchase proposals can link issued order evidence.")
    order = session.scalar(select(PurchaseOrder).where(PurchaseOrder.order_number == order_number))
    if order is None or order.dataset_version != decision.version:
        raise HTTPException(409, "Order and decision must belong to the same dataset version.")
    issue = session.scalar(select(PurchasingEvent).where(PurchasingEvent.order_id == order.id,
                                                        PurchasingEvent.kind == "issued"))
    approval = session.scalar(select(DecisionEvent.created_at).where(
        DecisionEvent.decision_id == identifier, DecisionEvent.status == "approved"))
    if issue is None or approval is None or utc(issue.created_at) < utc(approval):
        raise HTTPException(409, "The order must have an issuance event recorded after approval.")
    lines = [line for line in issue.response.get("lines", [])
             if (line.get("product"), line.get("store")) == (decision.product, decision.store)]
    if len(lines) != 1:
        raise HTTPException(409, "Issuance does not contain one unambiguous exact product/store line.")
    line = session.get(PurchaseOrderLine, lines[0]["id"])
    if line is None or line.order_id != order.id or (line.terms.get("product"), line.terms.get("store")) != (decision.product, decision.store):
        raise HTTPException(409, "Issued line evidence could not be verified.")
    existing = session.get(DecisionOutcomeLink, identifier)
    if existing:
        if existing.issuance_id != issue.id or existing.order_line_id != line.id or existing.reason != reason:
            raise HTTPException(409, "This decision already has an immutable outcome link.")
        return existing
    if session.scalar(select(DecisionOutcomeLink.decision_id).where(DecisionOutcomeLink.order_line_id == line.id)):
        raise HTTPException(409, "This issued order line is already attributed to another decision.")
    link = DecisionOutcomeLink(decision_id=identifier, order_line_id=line.id, issuance_id=issue.id,
                               linked_at=utc_now(), reason=reason)
    session.add(link)
    return link


def outcome(session, decision, link):
    data = {"decision_id": decision.id, "kind": decision.kind, "decision_status": decision.status,
            "product": decision.product, "store": decision.store, "version": decision.version,
            "projected_impact": decision.evidence.get("impact"),
            "outcome": "approved" if decision.status == "approved" else "unverified", "evidence": None}
    if link is None:
        return data
    line = session.get(PurchaseOrderLine, link.order_line_id)
    order = session.get(PurchaseOrder, line.order_id)
    issue = session.get(PurchasingEvent, link.issuance_id)
    count = received_by_line(session, order.id).get(line.id)
    billed = session.execute(select(PurchaseInvoice, PurchaseInvoiceLine, InvoiceReceiptAllocation.quantity)
        .join(PurchaseInvoiceLine, PurchaseInvoiceLine.invoice_id == PurchaseInvoice.id)
        .join(InvoiceReceiptAllocation, InvoiceReceiptAllocation.invoice_line_id == PurchaseInvoiceLine.id)
        .where(PurchaseInvoice.order_id == order.id, PurchaseInvoice.currency == order.currency,
               PurchaseInvoice.status == "posted", PurchaseInvoiceLine.order_line_id == line.id))
    cost, _ = net_posted_cost(billed, order.currency)
    quantum = currency_quantum(order.currency)

    def money(value):
        return format(currency_round(value, quantum), "f")

    comparable = cost is not None and count is not None and 0 < cost["net_units"] <= count
    basis = line.unit_cost * cost["net_units"] if comparable else None
    data.update(outcome="observed" if count is not None else "executed", evidence={
        "order_number": order.order_number, "order_status": order.status, "order_line_id": line.id,
        "issuance_id": issue.id, "issued_at": timestamp(issue.created_at), "linked_at": timestamp(link.linked_at),
        "reason": link.reason, "unit": line.terms.get("unit"), "currency": order.currency,
        "committed_units": line.quantity, "net_received_units": count,
        "unreceived_units": line.quantity - count if count is not None else None,
        "committed_cost": money(line.unit_cost * line.quantity), "invoice_evidence": cost,
        "agreed_cost_for_invoiced_units": money(basis) if comparable else None,
        "net_invoice_variance": money(Decimal(cost["net_purchase_cost"]) - basis) if comparable else None,
    })
    return data
