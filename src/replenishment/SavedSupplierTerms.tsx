import { Link } from 'react-router-dom'
import { formatCurrency } from '../ui/format'
import { useEffect, useRef, useState } from 'react'
import { useReadOnly } from '../capabilities'
import { supplierRequest, type SupplierTerm } from '../insights/supplierApi'
import { HistoricalLeadTimeEvidence, leadDate, type HistoricalLeadTime } from '../insights/HistoricalLeadTime'
import type { Inputs, LeadQuote, QuoteReference } from './api'

function SupplierLeadHistory({ version, product, store, term, leadDays }: {
  version: number; product: string; store: string | null; term: SupplierTerm; leadDays: number
}) {
  const [minimum, setMinimum] = useState('5')
  const [data, setData] = useState<HistoricalLeadTime | null>(null)
  const [status, setStatus] = useState('')
  const [busy, setBusy] = useState(false)
  const pending = useRef<AbortController | null>(null)
  useEffect(() => () => pending.current?.abort(), [])

  async function review() {
    const controller = new AbortController()
    pending.current?.abort()
    pending.current = controller
    setBusy(true); setData(null); setStatus('')
    try {
      const response = await fetch('/api/supplier-performance', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: controller.signal,
        body: JSON.stringify({ version, product, store, storeless: store === null, supplier_id: term.supplier_id,
          currency: term.currency, min_samples: Number(minimum), start: leadDate(-89), end: leadDate(0) }),
      })
      const report = await response.json()
      if (!response.ok) throw Error('Supplier lead-time history could not be loaded.')
      if (controller.signal.aborted) return
      if (report.rows.length) setData(report.rows[0].historical_lead_time)
      else setStatus(report.limited ? 'The exact scope exceeds the history limit.' : 'No issued orders match this supplier, item, store and currency.')
    } catch (cause) {
      if (!controller.signal.aborted) setStatus(cause instanceof Error ? cause.message : 'Supplier lead-time history could not be loaded.')
    } finally {
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  return <details className="da-table-details">
    <summary>Historical lead time</summary>
    <p>Calculated plan lead time: {leadDays} days. The history below is advisory and does not change your plan.</p>
    <label>Minimum lead-time samples<input type="number" min={1} max={100} step={1} value={minimum}
      onChange={event => { pending.current?.abort(); setBusy(false); setData(null); setStatus(''); setMinimum(event.target.value) }} /></label>
    <button type="button" className="da-text-button" disabled={busy || !/^([1-9][0-9]?|100)$/.test(minimum)}
      onClick={() => void review()}>Review historical lead time</button>
    {busy && <p role="status">Loading supplier lead-time history…</p>}
    {status && <p role="status">{status}</p>}
    {data && <HistoricalLeadTimeEvidence data={data} />}
  </details>
}

type Lookup = { rows: SupplierTerm[]; stock_code: string | null; limited: boolean }

export function SavedSupplierTerms({ version, product, store, values, leadDays, apply, applyLead }: {
  version: number; product: string; store: string | null; values: Inputs; leadDays: number
  apply: (values: Inputs, source: QuoteReference) => void; applyLead: (days: number, source: LeadQuote) => void
}) {
  const readOnly = useReadOnly()
  const [open, setOpen] = useState(false)
  const [revision, setRevision] = useState(0)
  const [result, setResult] = useState<Lookup | null>(null)
  const [selected, setSelected] = useState('')
  const [currencyConfirmed, setCurrencyConfirmed] = useState(false)
  const [status, setStatus] = useState('')
  const [error, setError] = useState('')
  const term = result?.rows.find(row => row.id === selected)
  useEffect(() => {
    if (!open || readOnly) return
    const controller = new AbortController()
    const query = new URLSearchParams({ version: String(version), product })
    if (store !== null) query.set('store', store)
    void supplierRequest<Lookup>('/terms?' + query, { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setResult(data) })
      .catch((failure: Error) => { if (!controller.signal.aborted) setError(failure.message) })
    return () => controller.abort()
  }, [version, product, store, revision, open, readOnly])
  if (readOnly) return null
  return <details className="da-table-details" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>Saved supplier terms</summary>
    {open && <>
      <p>Copy values explicitly into empty fields. Changed or archived quotes require review before export. Editing a copied field makes it a manual assumption.</p>
      <button type="button" className="da-text-button" onClick={() => {
        setResult(null); setSelected(''); setStatus(''); setError(''); setCurrencyConfirmed(false); setRevision(value => value + 1)
      }}>Refresh saved terms</button>
      {error && <p role="alert">{error}</p>}
      {!result && !error && <p role="status">Loading applicable terms…</p>}
      {result && !result.rows.length && <p>{result.stock_code ? 'No active terms for this stock item.' : 'No exact stock mapping for this product and store.'}</p>}
      {result && !result.rows.length && <p><Link to="/insights#supplier-management">Open Supplier Management</Link> to map the item and save a current quote per unit in the planning currency. Use Refresh saved terms after making changes.</p>}
      {result?.limited && <p>Showing the first 100 applicable terms.</p>}
      {!!result?.rows.length && <label>Saved supplier quote<select value={selected} onChange={event => {
        setSelected(event.target.value); setCurrencyConfirmed(false); setStatus('')
      }}><option value="">Select a supplier quote</option>
        {result.rows.map(row => <option key={row.id} value={row.id}>{row.supplier_name} · {row.supplier_sku} · {row.currency}</option>)}</select></label>}
      {term && <>
        <p>Supplier quote {formatCurrency(term.unit_cost == null ? null : Number(term.unit_cost), term.currency)} per {term.unit} · Pack {term.pack_size} ·
          {' '}Minimum {term.minimum_order ?? 'unconfigured'} · Maximum {term.max_order ?? 'unconfigured'} ·
          {' '}Quoted lead {term.lead_days ?? 'unavailable'} days.</p>
        {term.unit !== 'each' ? <p>Replenishment copies only terms quoted per each. Verify a unit conversion before entering other terms manually.</p> : <>
          <SupplierLeadHistory key={JSON.stringify([term.id, version, product, store])} version={version} product={product} store={store} term={term} leadDays={leadDays} />
          {term.unit_cost !== null && <label><input type="checkbox" checked={currencyConfirmed}
            onChange={event => setCurrencyConfirmed(event.target.checked)} /> The plan uses {term.currency}</label>}
          <button type="button" className="button" onClick={() => {
            const patch: Inputs = {}
            for (const field of ['unit_cost', 'pack_size', 'minimum_order', 'max_order'] as const) {
              const value = term[field]
              if ((values[field] === undefined || values[field] === '') && value !== null &&
                  (field !== 'unit_cost' || currencyConfirmed)) patch[field] = String(value)
            }
            if (Object.keys(patch).length) {
              apply(patch, { term_id: term.id, quote_revision: term.quote_revision }); setStatus('Terms copied into empty fields. Recalculate to use them.')
            } else setStatus('No eligible empty fields to copy.')
          }}>Copy saved terms to empty fields</button>
          {term.lead_days !== null && term.lead_days <= 30 &&
            <button type="button" className="da-text-button" onClick={() => {
              applyLead(term.lead_days!, { term_id: term.id, quote_revision: term.quote_revision, product, store }); setStatus('Quoted lead applied to all draft series. Recalculate to use it.')
            }}>Use quoted lead for entire draft</button>}
        </>}
      </>}
      {status && <p role="status">{status}</p>}
    </>}
  </details>
}
