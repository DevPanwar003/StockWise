import { useEffect, useRef, useState } from 'react'
import { supplierRequest, type SupplierTerm } from '../insights/supplierApi'

type Route = { donor: string; recipient: string; transit_days: string; minimum: string; capacity: string; transfer_unit_cost: string }
type Quote = { term_id: string; quote_revision: string; verified_on: string; capacity: string; manual_units: string; arrival_date: string }
export type Actions = {
  purchase_mode: 'replenishment' | 'none' | 'multi_supplier'; delay: string
  supplierProduct: string; supplierStore: string; supplierBudget: string; quotes: Quote[]
  transferProduct: string; transferConfirmed: boolean; routes: Route[]
}
const routeBlank = { donor: '', recipient: '', transit_days: '', minimum: '', capacity: '', transfer_unit_cost: '' }
export const blankActions: Actions = { purchase_mode: 'replenishment', delay: '0', supplierProduct: '',
  supplierStore: '', supplierBudget: '', quotes: [], transferProduct: '', transferConfirmed: false, routes: [] }

export function actionPayload(options: Actions, version: number, horizon: number, currency: string) {
  return { purchase_mode: options.purchase_mode, supplier_delay_days: Number(options.delay),
    multi: options.purchase_mode === 'multi_supplier' ? { version, horizon, currency,
      product: options.supplierProduct, store: options.supplierStore || null, budget: options.supplierBudget,
      quotes: options.quotes.map(row => ({ ...row, capacity: Number(row.capacity),
        manual_units: row.manual_units ? Number(row.manual_units) : null, arrival_date: row.arrival_date || null })) } : null,
    transfers: options.routes.length ? { product: options.transferProduct, confirms_same_each: options.transferConfirmed,
      routes: options.routes.map(row => ({ ...row, transit_days: Number(row.transit_days), capacity: Number(row.capacity),
        minimum: Number(row.minimum), transfer_unit_cost: row.transfer_unit_cost || null })) } : null,
  }
}

export function ScenarioActions({ name, options, onChange, version, readOnly }: {
  name: string; options: Actions; onChange: (next: Actions) => void; version: number; readOnly: boolean
}) {
  const [terms, setTerms] = useState<SupplierTerm[]>([])
  const [notice, setNotice] = useState('')
  const pending = useRef<AbortController | null>(null)
  const change = (patch: Partial<Actions>) => onChange({ ...options, ...patch })
  useEffect(() => () => pending.current?.abort(), [])
  async function loadQuotes() {
    pending.current?.abort()
    const controller = new AbortController()
    pending.current = controller
    setNotice('Loading applicable saved quotes…')
    const query = new URLSearchParams({ version: String(version), product: options.supplierProduct })
    if (options.supplierStore !== '') query.set('store', options.supplierStore)
    try {
      const result = await supplierRequest<{ rows: SupplierTerm[]; limited: boolean }>('/terms?' + query, { signal: controller.signal })
      if (controller.signal.aborted) return
      setTerms(result.rows); setNotice(result.rows.length ? result.limited ? 'First 100 saved terms.' : '' : 'No quotes for this exact mapping.')
    } catch (cause) {
      if (!controller.signal.aborted) setNotice(cause instanceof Error ? cause.message : 'Could not load supplier quotes.')
    }
  }

  return <details className="da-table-details">
    <summary>{name} purchases, delays and transfers</summary>
    <div className="sc-policy-fields">
      <label>{name} purchase strategy<select value={options.purchase_mode}
        onChange={e => change({ purchase_mode: e.target.value as Actions['purchase_mode'] })}>
        <option value="replenishment">Replenishment policy</option><option value="none">Manual commitments only</option>
        {!readOnly && <option value="multi_supplier">Saved multi-supplier quotes</option>}
      </select></label>
      <label>{name} supplier delay days<input type="number" min={0} max={29} required value={options.delay}
        onChange={e => change({ delay: e.target.value })} /></label>
    </div>
    {options.purchase_mode === 'multi_supplier' && <div className="sc-policy-fields">
      <label>{name} supplier product ID<input required value={options.supplierProduct} onChange={e => {
        pending.current?.abort(); setTerms([]); setNotice(''); change({ supplierProduct: e.target.value, quotes: [] })
      }} /></label>
      <label>{name} supplier store ID<input value={options.supplierStore} placeholder="Blank for storeless" onChange={e => {
        pending.current?.abort(); setTerms([]); setNotice(''); change({ supplierStore: e.target.value, quotes: [] })
      }} /></label>
      <label>{name} supplier allowance<input type="number" required min={0} max={1000000000} step=".001"
        value={options.supplierBudget} onChange={e => change({ supplierBudget: e.target.value })} /></label>
      <button type="button" className="da-text-button" disabled={!options.supplierProduct} onClick={() => void loadQuotes()}>Load {name.toLowerCase()} supplier quotes</button>
      {notice && <p role="status">{notice}</p>}
      {terms.map(term => {
        const selected = options.quotes.find(row => row.term_id === term.id)
        const update = (patch: Partial<Quote>) => change({ quotes: options.quotes.map(row => row.term_id === term.id ? { ...row, ...patch } : row) })
        return <div key={term.id}>
          <label><span><input type="checkbox" checked={Boolean(selected)} disabled={!selected && options.quotes.length >= 20}
            onChange={() => change({ quotes: selected ? options.quotes.filter(row => row.term_id !== term.id) :
              [...options.quotes, { term_id: term.id, quote_revision: term.quote_revision, verified_on: '', capacity: '', manual_units: '', arrival_date: '' }] })} />
            {term.supplier_name} · {term.supplier_sku} · {term.unit_cost ?? 'Unpriced'} {term.currency}</span></label>
          {selected && <>
            <label>Quote confirmed on<input type="date" required value={selected.verified_on} onChange={e => update({ verified_on: e.target.value })} /></label>
            <label>Available capacity<input required type="number" min={0} max={1000000} value={selected.capacity} onChange={e => update({ capacity: e.target.value })} /></label>
            <label>Manual committed units<input type="number" min={0} max={1000000} value={selected.manual_units} onChange={e => update({ manual_units: e.target.value })} /></label>
            <label>Confirmed arrival date<input type="date" value={selected.arrival_date} onChange={e => update({ arrival_date: e.target.value })} /></label>
          </>}
        </div>
      })}
    </div>}
    {!readOnly && <>
      <button type="button" className="da-text-button" disabled={options.routes.length >= 20}
        onClick={() => change({ routes: [...options.routes, { ...routeBlank }] })}>Add {name.toLowerCase()} transfer route</button>
      {options.routes.length > 0 && <>
        <label>{name} transfer product ID<input required value={options.transferProduct} onChange={e => change({ transferProduct: e.target.value })} /></label>
        <label><span><input type="checkbox" required checked={options.transferConfirmed} onChange={e => change({ transferConfirmed: e.target.checked })} />
          Transfer sites share the same product and each unit</span></label>
        {options.routes.map((row, index) => <fieldset key={index} className="sc-policy-fields">
          <legend>Transfer route {index + 1}</legend>
          {(['donor', 'recipient', 'transit_days', 'minimum', 'capacity', 'transfer_unit_cost'] as const).map(field => {
            const text = field === 'donor' || field === 'recipient'
            const labels = { donor: 'Donor store ID', recipient: 'Recipient store ID', transit_days: 'Transit days',
              minimum: 'Minimum transfer', capacity: 'Transfer capacity', transfer_unit_cost: 'Transfer cost per each' }
            return <label key={field}>{labels[field]}<input type={text ? 'text' : 'number'}
              min={field === 'transfer_unit_cost' ? 0 : 1} max={field === 'transit_days' ? 60 : field === 'transfer_unit_cost' ? 100000 : 1000000}
              step={field === 'transfer_unit_cost' ? '.001' : '1'} required={field !== 'transfer_unit_cost'} value={row[field]}
              onChange={e => change({ routes: options.routes.map((route, i) => i === index ? { ...route, [field]: e.target.value } : route) })} /></label>
          })}
          <button type="button" className="da-text-button" onClick={() => change({ routes: options.routes.filter((_, i) => i !== index) })}>Remove route {index + 1}</button>
        </fieldset>)}
      </>}
    </>}
  </details>
}
