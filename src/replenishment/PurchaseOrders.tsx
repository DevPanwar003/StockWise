import { formatCurrency } from '../ui/format'
import { CurrencySelect } from '../ui/CurrencySelect'
import { useSession } from '../SessionGate'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useReadOnly } from '../capabilities'
import { supplierRequest, type Page, type Supplier, type SupplierTerm } from '../insights/supplierApi'
import { PurchaseInvoices } from './PurchaseInvoices'
import { GoodsReceipts } from './GoodsReceipts'
import type { EvidenceReceipt } from './api'

type Status = 'draft' | 'issued' | 'partially_received' | 'received' | 'cancelled'
type Summary = { id: string; order_number: string; status: Status; supplier: { code: string; name: string }; currency: string }
type Line = {
  id: string; product: string; store: string | null; term_id: string; quantity: number; unit_cost: string
  outstanding_quantity: number; received_quantity: number; cancelled_quantity: number
  promised_date: string; supplier_sku: string
}
type Order = Summary & { revision: number; supplier_id: string; dataset_version: number; source_plan_id: string | null;
  lines: Line[]; total: string; events?: { kind: string; at: string }[] }
type DraftLine = {
  id: string; product: string; store: string; term_id: string; quantity: string; unit_cost: string; promised_date: string
  terms: SupplierTerm[]; frozen?: boolean; label?: string
}
type Verified = { inputs: object; evidence: EvidenceReceipt; lines: { product: string; store: string | null; quantity: number }[] }

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch('/api' + path, {
    ...options, headers: options?.body ? { 'Content-Type': 'application/json' } : undefined,
  })
  const body = await response.json()
  const detail = body.detail
  if (!response.ok) throw Error(typeof detail === 'string' ? detail : detail?.message ?? detail?.[0]?.msg ?? 'Purchase order request failed.')
  return body as T
}

const reason = (error: unknown) => error instanceof Error ? error.message : 'Purchase order request failed.'
const emptyLine = (product = '', store = '', quantity = ''): DraftLine => ({
  id: crypto.randomUUID(), product, store, quantity, term_id: '', unit_cost: '', promised_date: '', terms: [],
})
const blank = { rows: [], next_offset: null }
const ORDERS = '/purchase-orders'

export function PurchaseOrders({ version, verified }: { version?: number; verified?: Verified }) {
  const readOnly = useReadOnly()
  const canProcure = useSession().can('procure')
  const [open, setOpen] = useState(false)
  const [rows, setRows] = useState<Page<Summary>>(blank)
  const [suppliers, setSuppliers] = useState<Page<Supplier>>(blank)
  const [supplierOffset, setSupplierOffset] = useState(0)
  const [filter, setFilter] = useState('')
  const [offset, setOffset] = useState(0)
  const [revision, refresh] = useState(0)
  const [order, setOrder] = useState<Order | null>(null)
  const [mode, setMode] = useState<'manual' | 'convert' | 'edit'>()
  const [proofId, setProofId] = useState('')
  const [confirm, setConfirm] = useState<'issue' | 'cancel'>()
  const [number, setNumber] = useState('')
  const [supplier, setSupplier] = useState('')
  const [currency, setCurrency] = useState('')
  const [lines, setLines] = useState<DraftLine[]>([])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const lastWrite = useRef<{ fingerprint: string; id: string } | null>(null)
  const detailRequest = useRef<AbortController | null>(null)
  useEffect(() => () => detailRequest.current?.abort(), [])

  useEffect(() => {
    if (!open || readOnly) return
    const controller = new AbortController()
    const query = new URLSearchParams({ offset: String(offset) })
    if (filter) query.set('status', filter)
    void request<Page<Summary>>(ORDERS + '?' + query, { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setRows(data) })
      .catch(cause => { if (!controller.signal.aborted) setError(reason(cause)) })
    return () => controller.abort()
  }, [open, readOnly, filter, offset, revision])

  useEffect(() => {
    if (!open || readOnly) return
    const controller = new AbortController()
    void supplierRequest<Page<Supplier>>('?offset=' + supplierOffset, { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setSuppliers(data) })
      .catch(cause => { if (!controller.signal.aborted) setError(reason(cause)) })
    return () => controller.abort()
  }, [open, readOnly, supplierOffset, revision])

  async function inspect(id: string) {
    detailRequest.current?.abort()
    const controller = new AbortController()
    detailRequest.current = controller
    try {
      const next = await request<Order>(ORDERS + '/' + id, { signal: controller.signal })
      if (!controller.signal.aborted) setOrder(next)
    } catch (cause) {
      if (!controller.signal.aborted) setError(reason(cause))
    }
  }

  function start(kind: 'manual' | 'convert') {
    detailRequest.current?.abort()
    setMode(kind); setNumber(''); setSupplier(''); setCurrency(''); setConfirm(undefined); setError('')
    setProofId(kind === 'convert' ? verified?.evidence.id ?? '' : '')
    setLines(kind === 'convert' ? (verified?.lines ?? []).map(line =>
      emptyLine(line.product, line.store ?? '', String(line.quantity))) : [emptyLine()])
  }

  function edit() {
    if (!order) return
    setMode('edit'); setConfirm(undefined); setError('')
    setLines(order.lines.map(line => ({
      ...line, id: crypto.randomUUID(), store: line.store ?? '', quantity: String(line.quantity),
      terms: [], frozen: true, label: line.supplier_sku,
    })))
  }

  function patch(id: string, values: Partial<DraftLine>) {
    setLines(current => current.map(line => line.id === id ? { ...line, ...values } : line))
  }

  async function find(line: DraftLine) {
    const dataset = mode === 'edit' ? order?.dataset_version : version
    const supplierId = mode === 'edit' ? order?.supplier_id : supplier
    const code = mode === 'edit' ? order?.currency : currency
    if (!dataset || !supplierId || !code || !line.product) {
      setError('Select a supplier and currency, then enter the exact product and store.')
      return
    }
    setBusy(true); setError('')
    try {
      const query = new URLSearchParams({ version: String(dataset), product: line.product })
      if (line.store) query.set('store', line.store)
      const lookup = await supplierRequest<{ rows: SupplierTerm[] }>('/terms?' + query)
      const terms = lookup.rows.filter(term => term.supplier_id === supplierId && term.currency === code && term.unit === 'each')
      patch(line.id, { terms, term_id: '' })
      if (!terms.length) setError('No active per-each terms match that exact series, supplier and currency.')
    } catch (cause) { setError(reason(cause)) }
    finally { setBusy(false) }
  }

  async function write(path: string, method: string, data: object) {
    setBusy(true); setError('')
    try {
      const fingerprint = JSON.stringify([path, method, data])
      if (lastWrite.current?.fingerprint !== fingerprint) lastWrite.current = { fingerprint, id: crypto.randomUUID() }
      const saved = await request<Order>(path, {
        method, body: JSON.stringify({ ...data, request_id: lastWrite.current.id }),
      })
      setOrder(saved); setMode(undefined); setConfirm(undefined); refresh(value => value + 1)
      await inspect(saved.id)
    } catch (cause) { setError(reason(cause)) }
    finally { setBusy(false) }
  }

  const matchingProof = !!verified && proofId === verified.evidence.id
  async function submit(event: FormEvent) {
    event.preventDefault()
    const scheduled = lines.map(line => ({ term_id: line.term_id, promised_date: line.promised_date }))
    if (mode === 'convert') {
      if (!matchingProof || !verified) return
      const purchase = { order_number: number, supplier_id: supplier, currency, lines: scheduled }
      // The nested purchase request carries the idempotency key.
      const fingerprint = JSON.stringify([verified.evidence.signature, purchase])
      if (lastWrite.current?.fingerprint !== fingerprint) lastWrite.current = { fingerprint, id: crypto.randomUUID() }
      setBusy(true); setError('')
      try {
        const saved = await request<Order>('/replenishment/convert', { method: 'POST', body: JSON.stringify({
          inputs: verified.inputs, evidence: verified.evidence, purchase: { ...purchase, request_id: lastWrite.current.id },
        }) })
        setOrder(saved); setMode(undefined); refresh(value => value + 1); await inspect(saved.id)
      } catch (cause) { setError(reason(cause)) }
      finally { setBusy(false) }
      return
    }
    const payload = scheduled.map((line, index) => ({ ...line, quantity: Number(lines[index].quantity),
      unit_cost: lines[index].unit_cost || null }))
    if (mode === 'edit' && order) await write(ORDERS + '/' + order.id, 'PUT', { expected_revision: order.revision, lines: payload })
    else await write(ORDERS, 'POST', { version, order_number: number, supplier_id: supplier, currency, lines: payload })
  }

  if (readOnly || !canProcure) return null
  return <details className="panel da-table-details" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>Purchase Orders</summary>
    {open && <div className="ins-results">
      <p className="da-panel-note">Draft and issue purchase orders internally. Issuing retains agreed terms and has no stock or supplier communication effects.</p>
      {error && <p className="da-panel-note" role="alert">{error}</p>}
      <div className="ins-class-controls">
        <label>Order status filter<select value={filter} onChange={event => { setFilter(event.target.value); setOffset(0) }}>
          <option value="">All statuses</option><option value="draft">Draft</option><option value="issued">Issued</option><option value="partially_received">Partially received</option><option value="received">Received</option><option value="cancelled">Cancelled</option>
        </select></label>
        <button className="button" type="button" disabled={!version || busy} onClick={() => start('manual')}>New manual draft</button>
        <button className="button" type="button" disabled={!verified || busy} onClick={() => start('convert')}>Convert verified plan</button>
      </div>
      {mode && <form onSubmit={submit} aria-label="Purchase order draft">
        <fieldset disabled={busy}>
          <p className="da-panel-note">{mode === 'convert' ? 'Every positive plan line must match a saved quote from one supplier and currency.' :
            mode === 'edit' ? 'Existing lines retain their original terms when edited.' : 'Select saved terms for each exact stock series.'}</p>
          {mode !== 'edit' && <div className="ins-class-controls">
            <label>Order number<input required maxLength={120} value={number} onChange={event => setNumber(event.target.value)} /></label>
            <label>Order supplier<select required value={supplier} onChange={event => {
              setSupplier(event.target.value); setLines(previous => previous.map(line => ({ ...line, term_id: '', terms: [] })))
            }}><option value="">Select supplier</option>
              {suppliers.rows.filter(row => !row.archived).map(row => <option key={row.id} value={row.id}>{row.code} · {row.name}</option>)}</select></label>
            <button type="button" className="da-text-button" disabled={!supplierOffset} onClick={() => setSupplierOffset(supplierOffset - 100)}>Previous suppliers</button>
            <button type="button" className="da-text-button" disabled={suppliers.next_offset === null}
              onClick={() => setSupplierOffset(suppliers.next_offset ?? 0)}>Next suppliers</button>
            <label>Order currency<CurrencySelect required value={currency} onChange={event => {
              setCurrency(event.target.value.toUpperCase()); setLines(previous => previous.map(line => ({ ...line, term_id: '', terms: [] })))
            }} /></label>
          </div>}
          {lines.map((line, index) => <fieldset className="ins-class-controls" key={line.id}>
            <legend>Order line {index + 1}</legend>
            <label>Order product ID<input required maxLength={4096} readOnly={mode === 'convert' || line.frozen} value={line.product}
              onChange={event => patch(line.id, { product: event.target.value, terms: [], term_id: '' })} /></label>
            <label>Order store ID<input maxLength={4096} readOnly={mode === 'convert' || line.frozen} value={line.store}
              onChange={event => patch(line.id, { store: event.target.value, terms: [], term_id: '' })} /></label>
            {!line.frozen && <button type="button" className="da-text-button" onClick={() => void find(line)}>Find saved terms</button>}
            <label>Order line terms<select required value={line.term_id} disabled={line.frozen}
              onChange={event => patch(line.id, { term_id: event.target.value })}>
              <option value="">Select terms</option>
              {line.frozen && <option value={line.term_id}>{line.label}</option>}
              {line.terms.map(term => <option key={term.id} value={term.id}>{term.supplier_sku} · {term.unit_cost ?? 'unpriced'}</option>)}
            </select></label>
            <label>Order line quantity<input type="number" min={1} max={1000000} step={1} required readOnly={mode === 'convert'}
              value={line.quantity} onChange={event => patch(line.id, { quantity: event.target.value })} /></label>
            {mode !== 'convert' && <label>Agreed unit cost<input type="number" min={0} max={100000} step=".01" value={line.unit_cost}
              onChange={event => patch(line.id, { unit_cost: event.target.value })} /></label>}
            <label>Promised delivery date<input type="date" required value={line.promised_date}
              onChange={event => patch(line.id, { promised_date: event.target.value })} /></label>
            {mode !== 'convert' && lines.length > 1 && <button type="button" className="da-text-button"
              onClick={() => setLines(lines.filter(item => item.id !== line.id))}>Remove order line {index + 1}</button>}
          </fieldset>)}
          <div className="ins-class-controls">
            {mode !== 'convert' && <button type="button" className="da-text-button" disabled={lines.length >= 100}
              onClick={() => setLines([...lines, emptyLine()])}>Add order line</button>}
            <button type="submit" className="button" disabled={mode === 'convert' && !matchingProof}>
              {mode === 'convert' ? 'Create draft from plan' : mode === 'edit' ? 'Save draft changes' : 'Create purchase draft'}</button>
            <button type="button" className="da-text-button" onClick={() => setMode(undefined)}>Close draft form</button>
          </div>
        </fieldset>
      </form>}
      <div className="ins-class-controls">
        <button type="button" className="da-text-button" disabled={!offset} onClick={() => setOffset(offset - 50)}>Previous orders</button>
        <button type="button" className="da-text-button" disabled={rows.next_offset === null} onClick={() => setOffset(rows.next_offset ?? 0)}>Next orders</button>
      </div>
      {!rows.rows.length && <p className="da-panel-note">No purchase orders match this filter.</p>}
      <div className="table-scroll da-table" role="region" aria-label="Purchase orders list" tabIndex={0}>
        <table><thead><tr><th scope="col">Order</th><th scope="col">Supplier</th><th scope="col">Status</th></tr></thead>
          <tbody>{rows.rows.map(row => <tr key={row.id}><th scope="row"><button type="button" className="da-text-button" disabled={busy}
            onClick={() => { setMode(undefined); setConfirm(undefined); setError(''); setOrder(null); void inspect(row.id) }}>{row.order_number}</button></th>
            <td>{row.supplier.name}</td><td>{row.status.replaceAll('_', ' ')}</td></tr>)}</tbody></table>
      </div>
      {order && <section aria-label="Purchase order details" className="ins-class-evidence">
        <h3>{order.order_number} · {order.status.replaceAll('_', ' ')}</h3>
        <p>{order.supplier.name} · Revision {order.revision} · {formatCurrency(Number(order.total), order.currency)}</p>
        {order.source_plan_id && <p>Created from verified plan {order.source_plan_id.slice(0, 12)}.</p>}
        <ul>{order.lines.map(line => <li key={line.term_id}>
          {line.product}{line.store !== null && ' · ' + line.store} · Supplier SKU {line.supplier_sku} · {line.quantity} × {line.unit_cost}
          {' '}· Promised {line.promised_date} · Received {line.received_quantity} · Outstanding {line.outstanding_quantity}
          {!!line.cancelled_quantity && ` · Cancelled ${line.cancelled_quantity}`}</li>)}</ul>
        {order.events && <p>History · {order.events.map(event => event.kind).join(' · ')}</p>}
        {order.status === 'draft' && !mode && <>
          <button type="button" className="da-text-button" disabled={busy} onClick={edit}>Edit purchase draft</button>
          <button type="button" className="button" disabled={busy} onClick={() => setConfirm('issue')}>Issue order</button>
        </>}
        {order.status !== 'cancelled' && order.status !== 'received' && !mode && <button type="button" className="da-text-button" disabled={busy}
          onClick={() => setConfirm('cancel')}>Cancel order</button>}
        {order.status !== 'draft' && !mode && <GoodsReceipts key={order.id} order={order} onChanged={() => {
          refresh(value => value + 1); void inspect(order.id)
        }} />}
        {order.status !== 'draft' && !mode && <PurchaseInvoices key={'invoice-' + order.id}
          orderId={order.id} currency={order.currency} orderRevision={order.revision} onChanged={() => void inspect(order.id)} />}
        {confirm && <div role="group" aria-label="Confirm order transition">
          <p>{confirm === 'issue' ? 'Issue this order and freeze its terms?' : 'Cancel this order and preserve its history?'}</p>
          <button type="button" className="button" disabled={busy} onClick={() => void write(ORDERS + '/' + order.id + '/transition', 'POST',
            { expected_revision: order.revision, action: confirm })}>{confirm === 'issue' ? 'Confirm issue' : 'Confirm cancellation'}</button>
          <button type="button" className="da-text-button" onClick={() => setConfirm(undefined)}>Keep current status</button>
        </div>}
      </section>}
    </div>}
  </details>
}
