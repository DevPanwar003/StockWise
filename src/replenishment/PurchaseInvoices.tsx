import { formatCurrency } from '../ui/format'
import { useEffect, useRef, useState, type FormEvent } from 'react'

type Match = {
  product: string; store: string | null; delivery_reference: string; agreed_unit_cost: string
  ordered_quantity: number; receipt_quantity: number; net_invoiced_quantity: number; billable_quantity: number
}
type Billable = Match & { id: string }
type Line = Match & { id: string; receipt_line_id: string; quantity: number; unit_cost: string; tax: string; discount: string
  quoted_unit_cost: string | null; discrepancies: string[] }
type Invoice = { id: string; invoice_number: string; invoice_date: string; currency: string; status: 'draft' | 'posted'
  revision: number; credit_of_id: string | null; reason: string | null; matching_status: string; lines: Line[]
  totals: { subtotal: string; tax: string; discount: string; total: string } }
type Page = { rows: Invoice[]; next_offset: number | null; billable: Billable[] }
type LineDraft = { receipt_line_id: string; quantity: string; unit_cost: string; tax: string; discount: string }

const day = () => new Date().toISOString().slice(0, 10)
const empty: Page = { rows: [], next_offset: null, billable: [] }

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch('/api/purchase-orders/' + path, {
    ...options, headers: options?.body ? { 'Content-Type': 'application/json' } : undefined,
  })
  const data = await response.json()
  if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : data.detail?.[0]?.msg ?? 'Invoice request failed.')
  return data as T
}

export function PurchaseInvoices({ orderId, currency, orderRevision, onChanged }: {
  orderId: string; currency: string; orderRevision: number; onChanged: () => void
}) {
  const [open, setOpen] = useState(false)
  const [page, setPage] = useState(empty)
  const [offset, setOffset] = useState(0)
  const [revision, reload] = useState(0)
  const [number, setNumber] = useState('')
  const [date, setDate] = useState(day)
  const [editing, setEditing] = useState<Invoice | null>(null)
  const [draftOpen, setDraftOpen] = useState(false)
  const [selected, setSelected] = useState('')
  const [lines, setLines] = useState<LineDraft[]>([])
  const [confirm, setConfirm] = useState<Invoice | null>(null)
  const [credit, setCredit] = useState<Invoice | null>(null)
  const [reason, setReason] = useState('')
  const [creditLines, setCreditLines] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const token = useRef<{ signature: string; id: string } | null>(null)
  const path = orderId + '/invoices'

  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    setLoading(true)
    void request<Page>(path + '?offset=' + offset, { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setPage(data) })
      .catch(error => { if (!controller.signal.aborted) setError(error.message) })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [open, path, offset, revision, orderRevision])

  function start(invoice: Invoice | null) {
    setEditing(invoice); setDraftOpen(true); setCredit(null); setConfirm(null); setError('')
    setNumber(invoice?.invoice_number ?? ''); setDate(invoice?.invoice_date ?? day()); setSelected('')
    setLines(invoice?.lines.map(line => ({ receipt_line_id: line.receipt_line_id, quantity: String(line.quantity),
      unit_cost: line.unit_cost, tax: line.tax, discount: line.discount })) ?? [])
  }

  async function write(url: string, method: string, body: object) {
    setBusy(true); setError('')
    try {
      const signature = JSON.stringify([url, method, body])
      if (token.current?.signature !== signature) token.current = { signature, id: crypto.randomUUID() }
      await request<Invoice>(url, { method, body: JSON.stringify({ ...body, request_id: token.current.id }) })
      setDraftOpen(false); setCredit(null); setConfirm(null); setOffset(0); reload(value => value + 1); onChanged()
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Invoice request failed.') }
    finally { setBusy(false) }
  }

  function save(event: FormEvent) {
    event.preventDefault()
    const payload = { invoice_number: number, invoice_date: date, currency,
      lines: lines.map(line => ({ ...line, quantity: Number(line.quantity), tax: line.tax || '0', discount: line.discount || '0' })) }
    void (editing ? write(path + '/' + editing.id, 'PUT', { ...payload, expected_revision: editing.revision }) : write(path, 'POST', payload))
  }

  function creditInvoice(event: FormEvent) {
    event.preventDefault()
    if (!credit) return
    void write(path + '/' + credit.id + '/credit', 'POST', { invoice_number: number, invoice_date: date, reason,
      lines: Object.entries(creditLines).filter(([, value]) => value !== '')
        .map(([original_line_id, value]) => ({ original_line_id, quantity: Number(value) })) })
  }

  const description = (line?: Billable) => line
    ? line.delivery_reference + ' · ' + line.product + (line.store === null ? '' : ' · ' + line.store) : 'Receipt line'
  const byId = new Map(page.billable.map(line => [line.id, line]))
  const money = (value?: string | null) => formatCurrency(value == null ? null : Number(value), currency)
  return <details className="da-table-details" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>Purchase Invoices</summary>
    {open && <>
      <p className="da-panel-note">Match invoice terms to the order and posted receipt. Posting leaves inventory unchanged. All amounts use {currency}.</p>
      {error && <p className="da-panel-note" role="alert">{error}</p>}
      {loading && <p className="da-panel-note" role="status">Loading invoice evidence…</p>}
      {page.billable.length > 0 && <div className="table-scroll da-table" role="region" aria-label="Outstanding billable receipts" tabIndex={0}>
        <table><thead><tr><th scope="col">Receipt and item</th><th scope="col">Ordered</th><th scope="col">Net received</th>
          <th scope="col">Net invoiced</th><th scope="col">Billable</th></tr></thead>
          <tbody>{page.billable.map(line => <tr key={line.id}><th scope="row">{description(line)}</th>
            <td>{line.ordered_quantity}</td><td>{line.receipt_quantity}</td><td>{line.net_invoiced_quantity}</td><td>{line.billable_quantity}</td></tr>)}</tbody>
        </table>
      </div>}
      <button type="button" className="button" disabled={busy || !page.billable.some(line => line.billable_quantity > 0)}
        onClick={() => start(null)}>New invoice draft</button>
      {draftOpen && <form aria-label="Invoice draft form" onSubmit={save}>
        <fieldset disabled={busy} className="ins-class-controls">
          <label>Invoice number<input required maxLength={120} value={number} onChange={event => setNumber(event.target.value)} /></label>
          <label>Invoice date<input required type="date" max={day()} value={date} onChange={event => setDate(event.target.value)} /></label>
          <label>Billable receipt line<select value={selected} onChange={event => setSelected(event.target.value)}>
            <option value="">Select receipt line</option>
            {page.billable.filter(row => row.billable_quantity > 0 && !lines.some(line => line.receipt_line_id === row.id)).map(row =>
              <option key={row.id} value={row.id}>{description(row)}</option>)}</select></label>
          <button type="button" className="da-text-button" disabled={!selected || lines.length >= 100} onClick={() => {
            setLines([...lines, { receipt_line_id: selected, quantity: '', unit_cost: '', tax: '', discount: '' }]); setSelected('')
          }}>Add invoice line</button>
        </fieldset>
        {lines.map((line, i) => <fieldset className="ins-class-controls" disabled={busy} key={line.receipt_line_id}>
          <legend>{description(byId.get(line.receipt_line_id))} · Agreed unit cost {money(byId.get(line.receipt_line_id)?.agreed_unit_cost)}</legend>
          {(['quantity', 'unit_cost', 'tax', 'discount'] as const).map((field, index) => <label key={field}>
            {['Invoiced quantity', 'Invoiced unit cost', 'Tax amount', 'Discount amount'][index]}<input
              type="number" required={index < 2} min={index === 0 ? 1 : 0} max={index === 0 ? 1000000 : index === 1 ? 100000 : 1000000000}
              step={index === 0 ? '1' : '.001'} value={line[field]} onChange={event => {
                setLines(lines.map(item => item.receipt_line_id === line.receipt_line_id ? { ...item, [field]: event.target.value } : item))
              }} /></label>)}
          <button type="button" className="da-text-button" onClick={() => setLines(lines.filter(item => item !== line))}>Remove invoice line {i + 1}</button>
        </fieldset>)}
        <button type="submit" className="button" disabled={busy || !lines.length}>Save invoice draft</button>
        <button type="button" className="da-text-button" onClick={() => setDraftOpen(false)}>Close invoice form</button>
      </form>}
      {!page.rows.length && !loading && <p className="da-panel-note">No invoices recorded for this order.</p>}
      {page.rows.map(invoice => <section key={invoice.id} aria-label={'Invoice ' + invoice.invoice_number}>
        <h4>{invoice.invoice_number} · {invoice.credit_of_id ? 'credit note' : invoice.status} · {invoice.matching_status}</h4>
        <p>{invoice.invoice_date} · Subtotal {money(invoice.totals.subtotal)} · Tax {money(invoice.totals.tax)} · Discount {money(invoice.totals.discount)}
          {' '}· Total {money(invoice.totals.total)}</p>
        <ul>{invoice.lines.map(line => <li key={line.id}>{line.delivery_reference} · {line.quantity} units · Quoted {money(line.quoted_unit_cost)}
          {' '}· Agreed {money(line.agreed_unit_cost)} · Invoiced {money(line.unit_cost)}
          {line.discrepancies.map(text => <p key={text}>{text}</p>)}</li>)}</ul>
        {invoice.status === 'draft' && <>
          <button type="button" className="da-text-button" disabled={busy} onClick={() => start(invoice)}>Edit invoice draft</button>
          <button type="button" className="button" disabled={busy || invoice.matching_status !== 'matched'} onClick={() => setConfirm(invoice)}>Post invoice</button>
        </>}
        {invoice.status === 'posted' && !invoice.credit_of_id && <button type="button" className="da-text-button" disabled={busy}
          onClick={() => { setCredit(invoice); setDraftOpen(false); setConfirm(null); setNumber(''); setDate(day()); setReason(''); setCreditLines({}) }}>
          Record credit note</button>}
        {invoice.reason && <p>{invoice.reason}</p>}
        {confirm?.id === invoice.id && <div role="group" aria-label="Confirm invoice posting">
          <button type="button" className="button" disabled={busy} onClick={() => void write(
            path + '/' + invoice.id + '/post', 'POST', { expected_revision: invoice.revision })}>Confirm invoice posting</button>
          <button type="button" className="da-text-button" onClick={() => setConfirm(null)}>Keep invoice draft</button>
        </div>}
        {credit?.id === invoice.id && <form aria-label="Credit note form" className="ins-class-controls" onSubmit={creditInvoice}>
          <label>Credit note number<input required maxLength={120} value={number} onChange={event => setNumber(event.target.value)} /></label>
          <label>Credit note date<input required type="date" max={day()} value={date} onChange={event => setDate(event.target.value)} /></label>
          <label>Credit note reason<input required maxLength={500} value={reason} onChange={event => setReason(event.target.value)} /></label>
          {invoice.lines.map(line => <label key={line.id}>Credit quantity for {line.delivery_reference}<input type="number" min={1} max={line.quantity}
            value={creditLines[line.id] ?? ''} onChange={event => setCreditLines({ ...creditLines, [line.id]: event.target.value })} /></label>)}
          <button type="submit" className="button" disabled={busy}>Confirm credit note</button>
          <button type="button" className="da-text-button" onClick={() => setCredit(null)}>Close credit form</button>
        </form>}
      </section>)}
      <button type="button" className="da-text-button" disabled={!offset || busy} onClick={() => setOffset(offset - 50)}>Previous invoices</button>
      <button type="button" className="da-text-button" disabled={page.next_offset === null || busy}
        onClick={() => setOffset(page.next_offset ?? 0)}>Next invoices</button>
    </>}
  </details>
}
