import { useEffect, useRef, useState, type FormEvent } from 'react'
import { percent, units } from '../demand-analytics/api'

const defaults = { on_time_rate: '30', fulfilment_rate: '30', otif_rate: '40', invoice_match_rate: '0' }
const labels = { on_time_rate: 'On-time weight', fulfilment_rate: 'Fulfilment weight',
  otif_rate: 'OTIF weight', invoice_match_rate: 'Invoice matching weight' }
const weights = Object.keys(defaults) as (keyof typeof defaults)[]
const dateAt = (days: number) => new Date(Date.now() + days * 86400000).toISOString().slice(0, 10)
const formatted = (value: number | null, style = units) => value === null ? 'Unavailable' : style(value)
type Supplier = {
  supplier_id: string; code: string; name: string; archived: boolean; score: number | null
  orders: number; outstanding_orders: number; overdue_orders: number; cancelled_orders: number
  outstanding_units: number; overdue_units: number; cancelled_units: number
  due_lines: number; due_units: number; fulfilled_due_units: number; on_time_lines: number; otif_lines: number
  on_time_rate: number | null; fulfilment_rate: number | null; otif_rate: number | null
  lead_samples: number; lead_mean_days: number | null; lead_median_days: number | null; lead_std_days: number | null
  posted_invoices: number; credit_notes: number; credited_units: number; net_invoiced_units: number
  invoice_samples: number | null; draft_invoice_discrepancies: number | null; invoice_match_rate: number | null
  agreed_value: string | null; invoiced_value: string | null; price_variance: string | null
  price_variance_ratio: number | null; credit_base: string | null; net_tax: string | null; net_discount: string | null
  actions: string[]
}
type Report = { rows: Supplier[]; limited: boolean; max_lines: number; currency: string; line_count: number }

export function SupplierPerformance({ version }: { version?: number }) {
  const [start, setStart] = useState(() => dateAt(-89))
  const [end, setEnd] = useState(() => dateAt(0))
  const [product, setProduct] = useState('')
  const [store, setStore] = useState('')
  const [storeless, setStoreless] = useState(false)
  const [currency, setCurrency] = useState('')
  const [minimum, setMinimum] = useState('5')
  const [draft, setDraft] = useState<Record<keyof typeof defaults, string>>(defaults)
  const [report, setReport] = useState<Report | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const pending = useRef<AbortController | null>(null)
  useEffect(() => () => pending.current?.abort(), [])

  function clear() {
    pending.current?.abort(); setReport(null); setError(''); setBusy(false)
  }

  async function evaluate(event: FormEvent) {
    event.preventDefault()
    clear()
    const controller = new AbortController()
    pending.current = controller
    setBusy(true)
    try {
      const response = await fetch('/api/supplier-performance', {
        method: 'POST', signal: controller.signal, headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ version, start, end, currency, product: product || undefined,
          store: storeless ? undefined : store || undefined, storeless, min_samples: Number(minimum),
          weights: Object.fromEntries(weights.map(key => [key, Number(draft[key])])) }),
      })
      const data = await response.json()
      if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : data.detail?.[0]?.msg ?? 'Supplier evidence is unavailable.')
      if (!controller.signal.aborted) setReport(data as Report)
    } catch (cause) {
      if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : 'Supplier evidence is unavailable.')
    } finally {
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  return <details className="da-table-details">
    <summary>Supplier performance scorecards</summary>
    <p className="da-panel-note">Compare posted purchasing evidence for one dataset version and currency. All quantities are in eaches.
      The period selects orders by issue date and includes evidence posted through the end date. Category filters have no effect on purchasing records.</p>
    {!version ? <p className="da-panel-note">Activate a sales version to review its supplier history.</p> : <>
      <form className="ins-class-controls" onSubmit={evaluate}>
        <label>Performance start<input type="date" required max={end} value={start}
          onChange={e => { clear(); setStart(e.target.value) }} /></label>
        <label>Performance end<input type="date" required min={start} max={dateAt(0)} value={end}
          onChange={e => { clear(); setEnd(e.target.value) }} /></label>
        <label>Performance currency<input pattern="[A-Z]{3}" maxLength={3} required value={currency} placeholder="USD"
          onChange={e => { clear(); setCurrency(e.target.value.toUpperCase()) }} /></label>
        <label>Performance product ID<input maxLength={4096} value={product} placeholder="All products"
          onChange={e => { clear(); setProduct(e.target.value) }} /></label>
        <label>Performance store ID<input maxLength={4096} disabled={storeless} value={store} placeholder="All stores"
          onChange={e => { clear(); setStore(e.target.value) }} /></label>
        <label><span><input className="ins-finance-check" type="checkbox" checked={storeless}
          onChange={e => { clear(); setStoreless(e.target.checked) }} /> Storeless series only</span></label>
        <details><summary>Configure scorecard weights</summary>
          <label>Minimum supplier evidence<input type="number" required min={1} max={100} step="1" value={minimum}
            onChange={e => { clear(); setMinimum(e.target.value) }} /></label>
          {weights.map(key => <label key={key}>{labels[key]}<input type="number" min={0} max={100} step=".1" required value={draft[key]}
            onChange={e => { clear(); setDraft({ ...draft, [key]: e.target.value }) }} /></label>)}
        </details>
        <button className="button" type="submit" disabled={busy}>Evaluate supplier performance</button>
      </form>
      <p className="da-panel-note">On-time requires accepted units by the promised date. OTIF requires the full line quantity by that date.
        Fulfilment counts net received units by period end. Lines cancelled by their promised day are excluded from service rates.
        Lead-time variability is sample standard deviation across accepted receipt lines. Scores are weighted summaries of observed rates.</p>
      {busy && <p className="da-panel-note" role="status">Calculating supplier evidence…</p>}
      {error && <p className="da-panel-note" role="alert">{error}</p>}
      {report?.limited && <p className="da-panel-note">Narrow the exact scope or period. More than {report.max_lines} lines match this report.</p>}
      {report && !report.limited && !report.rows.length && <p className="da-panel-note">No issued supplier history matches this scope and currency.</p>}
      {!!report?.rows.length && <>
        <p className="da-panel-note">{report.line_count} issued lines · Each · {report.currency}</p>
        <div className="table-scroll da-table" tabIndex={0} role="region" aria-label="Supplier scorecards">
          <table><thead><tr><th scope="col">Supplier</th><th scope="col">Score / 100</th><th scope="col">On time</th>
            <th scope="col">Fulfilment</th><th scope="col">OTIF</th><th scope="col">Outstanding orders</th><th scope="col">Overdue orders</th></tr></thead>
            <tbody>{report.rows.map(row => <tr key={row.supplier_id}>
              <th scope="row">{row.code} · {row.name}{row.archived && ' (archived)'}</th>
              <td>{row.score === null ? 'Insufficient evidence' : row.score.toFixed(1)}</td>
              <td>{formatted(row.on_time_rate, percent)}</td><td>{formatted(row.fulfilment_rate, percent)}</td>
              <td>{formatted(row.otif_rate, percent)}</td><td>{row.outstanding_orders}</td><td>{row.overdue_orders}</td>
            </tr>)}</tbody></table>
        </div>
        {report.rows.map(row => <details className="da-table-details" key={row.supplier_id}>
          <summary>{row.code} · {row.name} evidence</summary>
          <p className="da-panel-note">{row.on_time_lines} on-time and {row.otif_lines} OTIF of {row.due_lines} due lines.
            {' '}{row.fulfilled_due_units}/{row.due_units} due units fulfilled.
            {' '}{row.outstanding_units} outstanding, {row.overdue_units} overdue and {row.cancelled_units} cancelled units across {row.cancelled_orders} cancelled orders.</p>
          <p className="da-panel-note">Actual lead days · Mean {formatted(row.lead_mean_days)} · Median {formatted(row.lead_median_days)}
            {' '}· Sample SD {formatted(row.lead_std_days)} · {row.lead_samples} accepted receipt lines.</p>
          <p className="da-panel-note">{row.posted_invoices} posted invoices · {row.credit_notes} credits · {row.net_invoiced_units} net invoiced units ·
            {' '}Draft discrepancies {row.draft_invoice_discrepancies ?? 'unavailable for historical dates'} · Matching {formatted(row.invoice_match_rate, percent)}.</p>
          <p className="da-panel-note">Agreed {row.agreed_value ?? 'unavailable'} · Invoiced {row.invoiced_value ?? 'unavailable'} ·
            {' '}Price variance {row.price_variance ?? 'unavailable'} {report.currency} · Net tax {row.net_tax ?? 'unavailable'} ·
            {' '}Net discount {row.net_discount ?? 'unavailable'} · Credit base {row.credit_base ?? 'unavailable'} {report.currency} across {row.credited_units} units.</p>
          {row.actions.map(action => <p className="da-panel-note" key={action}>{action}</p>)}
        </details>)}
      </>}
    </>}
  </details>
}
