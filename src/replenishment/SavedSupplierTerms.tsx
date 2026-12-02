import { useEffect, useState } from 'react'
import { useReadOnly } from '../capabilities'
import { supplierRequest, type SupplierTerm } from '../insights/supplierApi'
import type { Inputs } from './api'

type Lookup = { rows: SupplierTerm[]; stock_code: string | null; limited: boolean }

export function SavedSupplierTerms({ version, product, store, values, apply, applyLead }: {
  version: number; product: string; store: string | null; values: Inputs
  apply: (values: Inputs) => void; applyLead: (days: number) => void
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
      <p>Copy values explicitly into this draft. Existing row values stay in place. Updates in Supplier Management do not change copied plans.</p>
      <button type="button" className="da-text-button" onClick={() => {
        setResult(null); setSelected(''); setStatus(''); setError(''); setCurrencyConfirmed(false); setRevision(value => value + 1)
      }}>Refresh saved terms</button>
      {error && <p role="alert">{error}</p>}
      {!result && !error && <p role="status">Loading applicable terms…</p>}
      {result && !result.rows.length && <p>{result.stock_code ? 'No active terms for this stock item.' : 'No exact stock mapping. Configure it in Insights → Supplier Management.'}</p>}
      {result?.limited && <p>Showing the first 100 applicable terms.</p>}
      {!!result?.rows.length && <label>Saved supplier quote<select value={selected} onChange={event => {
        setSelected(event.target.value); setCurrencyConfirmed(false); setStatus('')
      }}><option value="">Select a supplier quote</option>
        {result.rows.map(row => <option key={row.id} value={row.id}>{row.supplier_name} · {row.supplier_sku} · {row.currency}</option>)}</select></label>}
      {term && <>
        <p>{term.unit_cost ?? 'Cost unavailable'} {term.currency} per {term.unit} · Pack {term.pack_size} ·
          {' '}Minimum {term.minimum_order ?? 'unconfigured'} · Maximum {term.max_order ?? 'unconfigured'} ·
          {' '}Quoted lead {term.lead_days ?? 'unavailable'} days.</p>
        {term.unit !== 'each' ? <p>Replenishment copies only terms quoted per each. Verify a unit conversion before entering other terms manually.</p> : <>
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
              apply(patch); setStatus('Terms copied into empty fields. Recalculate to use them.')
            } else setStatus('No eligible empty fields to copy.')
          }}>Copy saved terms to empty fields</button>
          {term.lead_days !== null && term.lead_days <= 30 &&
            <button type="button" className="da-text-button" onClick={() => {
              applyLead(term.lead_days!); setStatus('Quoted lead applied to all draft series. Recalculate to use it.')
            }}>Use quoted lead for entire draft</button>}
        </>}
      </>}
      {status && <p role="status">{status}</p>}
    </>}
  </details>
}
