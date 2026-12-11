import { randomUUID } from 'node:crypto'
import { setTimeout as delay } from 'node:timers/promises'

const day = 86_400_000

export async function seedOperations(api, version, series, today, currency) {
  const unitCost = currency === 'INR' ? '65.00' : '2.00'
  const expiry = offset => new Date(new Date(today + 'T00:00:00Z').valueOf() + offset * day).toISOString().slice(0, 10)
  const transition = revision => ({ request_id: randomUUID(), expected_revision: revision })
  const snapshot = await api('/api/inventory-snapshots')
  if (!snapshot.active) {
    const simulated = snapshot.history.find(item => item.source === 'simulated') ??
      await api('/api/inventory-snapshots', { version, source: 'simulated' })
    await api('/api/inventory-snapshots/selection', { version, snapshot_id: simulated.id, expected_snapshot_id: null, confirmed: true })
  }
  const suppliers = await api('/api/suppliers')
  const supplier = suppliers.rows.find(item => item.code === 'DEMO-SUPPLY') ??
    await api('/api/suppliers', { code: 'DEMO-SUPPLY', name: 'Synthetic Demo Wholesale' })
  const base = '/api/suppliers/' + supplier.id + '/items'
  const terms = []
  for (const [index, [product, store]] of series.entries()) {
    const scope = new URLSearchParams({ version, product, store })
    const existing = (await api('/api/suppliers/terms?' + scope)).rows.find(item => item.supplier_id === supplier.id)
    if (existing) {
      terms.push(existing)
      continue
    }
    const stock_code = 'DEMO-' + (index + 1)
    await api('/api/suppliers/mappings', { version, product, store, stock_code, create_stock_item: true })
    terms.push(await api(base, {
      stock_code, supplier_sku: stock_code, unit: 'each', currency, unit_cost: unitCost,
      pack_size: 5, minimum_order: 5, max_order: 1000, lead_days: 4,
    }))
  }

  const purchases = '/api/purchase-orders'
  const orders = (await api(purchases)).rows
  for (const [index, term] of terms.slice(0, 2).entries()) {
    const number = 'DEMO-PO-0' + (index + 1)
    let order = orders.find(item => item.order_number === number) ??
      await api(purchases, {
        request_id: randomUUID(), version, supplier_id: supplier.id, currency, order_number: number,
        lines: [{ term_id: term.id, quantity: 20, promised_date: expiry(4) }],
      })
    const url = purchases + '/' + order.id
    if (order.status === 'draft') {
      await api(url + '/transition', { ...transition(order.revision), action: 'issue' })
    }
    order = await api(url)
    if (index === 1) continue
    const receipts = url + '/receipts'
    let receipt = (await api(receipts)).rows.find(item => item.delivery_reference === 'DEMO-DELIVERY') ??
      await api(receipts, {
        request_id: randomUUID(), delivery_reference: 'DEMO-DELIVERY', actual_date: today,
        lines: [{ order_line_id: order.lines[0].id, quantity: 20 }],
      })
    if (receipt.status === 'draft') receipt = await api(receipts + '/' + receipt.id + '/post', transition(receipt.revision))
    const invoices = url + '/invoices'
    let invoice = (await api(invoices)).rows.find(item => item.invoice_number === 'DEMO-INVOICE') ??
      await api(invoices, {
        request_id: randomUUID(), invoice_number: 'DEMO-INVOICE', invoice_date: today, currency,
        lines: [{ receipt_line_id: receipt.lines[0].id, quantity: 20, unit_cost: unitCost, tax: '0', discount: '0' }],
      })
    if (invoice.matching_status !== 'matched') throw new Error('Synthetic invoice failed the application match.')
    if (invoice.status === 'draft') invoice = await api(invoices + '/' + invoice.id + '/post', transition(invoice.revision))
    if (invoice.status !== 'posted') throw new Error('The synthetic invoice was not posted.')
  }

  await api('/api/alerts/evaluate', {})
  const scope = { kind: 'model_review', product: series[0][0], store: series[0][1] }
  const decisions = await api('/api/decisions?status=pending')
  if (!decisions.rows.some(row => row.scope.kind === scope.kind && row.scope.product === scope.product && row.scope.store === scope.store)) {
    const preview = await api('/api/decisions/preview', scope)
    await api('/api/decisions', { scope, revision: preview.revision, request_key: randomUUID() })
  }
  let report = (await api('/api/reports?cadence=daily')).rows.find(row => row.result?.report_id)
  if (!report) {
    await api('/api/reports/schedules/daily', { currency, confirmed_sales_currency: true }, undefined, 'PUT')
    const queued = await api('/api/reports/schedules/daily/run', {})
    const deadline = Date.now() + 20_000
    while (Date.now() < deadline) {
      report = (await api('/api/reports?cadence=daily')).rows.find(row => row.id === queued.id)
      if (report?.result?.report_id || report?.status === 'failed') break
      await delay(250)
    }
  }
  if (!report?.result?.report_id) throw new Error('The synthetic report did not complete.')
  return { orderCount: 2, reportId: report.result.report_id }
}
