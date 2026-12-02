"""Shared invoice receipt balance used by matching and receipt corrections."""
from sqlalchemy import case, func, select

from .invoice_models import InvoiceReceiptAllocation, PurchaseInvoice, PurchaseInvoiceLine
from .receipt_models import GoodsReceipt, GoodsReceiptLine


def invoiced_by_receipt_line(session, order_id):
    allocation = InvoiceReceiptAllocation
    signed = case((PurchaseInvoice.credit_of_id.is_not(None), -allocation.quantity), else_=allocation.quantity)
    return dict(session.execute(select(allocation.receipt_line_id, func.sum(signed)).select_from(allocation)
        .join(PurchaseInvoiceLine, PurchaseInvoiceLine.id == allocation.invoice_line_id)
        .join(PurchaseInvoice, PurchaseInvoice.id == PurchaseInvoiceLine.invoice_id)
        .where(PurchaseInvoice.order_id == order_id, PurchaseInvoice.status == "posted")
        .group_by(allocation.receipt_line_id)).all())


def corrected_by_receipt(session, order_id):
    return {(original, line): quantity for original, line, quantity in session.execute(
        select(GoodsReceipt.corrects_id, GoodsReceiptLine.order_line_id, func.sum(GoodsReceiptLine.quantity))
        .select_from(GoodsReceipt).join(GoodsReceiptLine, GoodsReceiptLine.receipt_id == GoodsReceipt.id)
        .where(GoodsReceipt.order_id == order_id, GoodsReceipt.corrects_id.is_not(None), GoodsReceipt.status == "posted")
        .group_by(GoodsReceipt.corrects_id, GoodsReceiptLine.order_line_id))}
