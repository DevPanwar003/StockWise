import { formatCurrency, formatValue } from '../ui/format'
import { CurrencySelect, supportedCurrencies } from '../ui/CurrencySelect'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { percent, units } from '../demand-analytics/api'
import { supplierRequest, type SupplierTerm } from '../insights/supplierApi'

type Selection = { product: string; store: string | null }
type Offer = {
  term_id: string; supplier: string | null; status: string; reason: string | null; due_lines?: number
  otif?: number | null; quoted_unit_price?: string; actual_invoiced_unit_price?: string | null
  arrival_date?: string; arrival_source?: string
}
type Result = {
  status: string; reason?: string; currency: string; history_note?: string | null
  rows: (Offer & { quantity: number; manual: boolean; quoted_total: string })[]; offers: Offer[]
  quoted_total?: string; remaining_budget?: string; projected_shortage?: number; baseline_shortage?: number
  confirmed_inbound?: number; open_purchase_order_lines?: number
}

const statuses: Record<string, string> = {
  optimal: 'Optimal within the modeled constraints', feasible: 'Verified feasible · optimality unconfirmed',
  feasible_timeout: 'Solver timed out · verified feasible allocation', timeout: 'Solver timed out without a verified allocation',
  infeasible: 'Infeasible inputs', manual_infeasible: 'Manual commitments are infeasible',
  not_verified: 'Allocation could not be independently verified', unavailable: 'Allocation unavailable',
}

export function MultiSupplierAdvice({ version }: { version: number }) {
  const [scope, setScope] = useState<Selection | null>(null)
  const [terms, setTerms] = useState<SupplierTerm[]>([])
  const [allocationCurrency, setAllocationCurrency] = useState('')
  const [chosen, setChosen] = useState<string[]>([])
  const [result, setResult] = useState<Result | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [lookupNotice, setLookupNotice] = useState('')
  const active = useRef<AbortController | null>(null)
  const today = new Date().toISOString().slice(0, 10)
  useEffect(() => () => active.current?.abort(), [])

  function reset() {
    active.current?.abort(); setError(''); setBusy(false); setResult(null)
  }

  async function load(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    reset(); setScope(null); setTerms([]); setChosen([]); setAllocationCurrency(''); setLookupNotice('')
    const data = new FormData(event.currentTarget)
    const next = { product: String(data.get('product')), store: String(data.get('store')) || null }
    const query = new URLSearchParams({ version: String(version), product: next.product })
    if (next.store !== null) query.set('store', next.store)
    const controller = new AbortController()
    active.current = controller; setBusy(true)
    try {
      const response = await supplierRequest<{ rows: SupplierTerm[]; limited: boolean }>('/terms?' + query,
        { signal: controller.signal })
      if (controller.signal.aborted) return
      setScope(next); setTerms(response.rows)
      setLookupNotice(response.limited ? 'Showing the first 100 saved terms.' :
        response.rows.length ? '' : 'No active quotes for this exact stock mapping.')
    } catch (cause) {
      if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : 'Could not load saved quotes.')
    } finally {
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  async function calculate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!scope) return
    reset()
    const data = new FormData(event.currentTarget)
    const quotes = chosen.map(id => {
      const field = (name: string) => String(data.get(name + id) ?? '')
      const term = terms.find(row => row.id === id)!
      return { term_id: id, quote_revision: term.quote_revision, capacity: Number(field('capacity')),
        verified_on: field('verified'), arrival_date: field('arrival') || null,
        manual_units: field('manual') !== '' ? Number(field('manual')) : null }
    })
    const controller = new AbortController()
    active.current = controller; setBusy(true)
    try {
      const response = await fetch('/api/multi-supplier', { method: 'POST', signal: controller.signal,
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({
          version, ...scope, quotes, currency: data.get('currency'), budget: data.get('budget'),
          horizon: Number(data.get('horizon')), ending_reserve: Number(data.get('reserve')),
          minimum_otif: data.get('otif') ? Number(data.get('otif')) / 100 : null,
        }) })
      const payload = await response.json()
      if (!response.ok) throw Error(typeof payload.detail === 'string' ? payload.detail :
        payload.detail?.message ?? payload.detail?.[0]?.msg ?? 'Supplier allocation failed.')
      if (!controller.signal.aborted) setResult(payload)
    } catch (cause) {
      if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : 'Supplier allocation failed.')
    } finally {
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  const quoteCurrencies = [...new Set(terms.map(term => term.currency).filter(code => supportedCurrencies.includes(code)))]
  const selectedCurrency = allocationCurrency || (quoteCurrencies.length === 1 ? quoteCurrencies[0] : '')
  const mixedQuotes = chosen.some(id => terms.find(term => term.id === id)?.currency !== selectedCurrency)

  return <details className="panel rp-rules">
    <summary>Multi-supplier allocation</summary>
    <p className="da-panel-note">Compare saved quotes for one exact stock series. This advice leaves inventory, purchase orders,
      and existing drafts unchanged. Enter any manual commitment against its supplier. Budget covers new quantities only.</p>
    <form className="ins-class-controls" onSubmit={load} onChange={() => {
      reset(); setScope(null); setChosen([]); setTerms([]); setLookupNotice('')
    }}>
      <label>Allocation product ID<input name="product" required maxLength={4096} /></label>
      <label>Allocation store ID<input name="store" maxLength={4096} placeholder="Blank for storeless" /></label>
      <button type="submit" className="button" disabled={busy}>Load allocation quotes</button>
    </form>
    {lookupNotice && <p role="status">{lookupNotice}</p>}
    {scope && terms.length > 0 && <form onSubmit={calculate} onChange={reset}>
      <div className="ins-class-controls">
        <label>Allocation currency<CurrencySelect name="currency" required allowed={quoteCurrencies} value={selectedCurrency}
          onChange={event => setAllocationCurrency(event.target.value)} /></label>
        <label>Allocation budget<input name="budget" type="number" required min={0} max={1000000000} step=".001" /></label>
        <label>Allocation horizon<select name="horizon" defaultValue="14"><option value="7">7 days</option>
          <option value="14">14 days</option><option value="30">30 days</option></select></label>
        <label>Ending reserve allowance<input name="reserve" type="number" min={0} max={1000000} defaultValue={0} required /></label>
        <label>Minimum historical OTIF % (optional)<input name="otif" type="number" min={0} max={100} step=".1" /></label>
      </div>
      {terms.map(term => {
        const included = chosen.includes(term.id)
        return <fieldset className="ins-class-controls" key={term.id}>
          <legend>{term.supplier_name} · {term.supplier_sku}</legend>
          <label><span><input type="checkbox" checked={included} disabled={!included && chosen.length >= 20}
            onChange={() => setChosen(ids => included ? ids.filter(id => id !== term.id) : [...ids, term.id])} />
            Include quote</span></label>
          <p>Supplier quote {term.unit_cost == null ? 'Unavailable' : formatCurrency(Number(term.unit_cost), term.currency)} per {term.unit} · Pack {term.pack_size} ·
            MOQ {term.minimum_order ?? 'none'} · Maximum {term.max_order ?? 'unconfigured'} · Lead {term.lead_days ?? 'unavailable'} days.</p>
          {included && <>
            <label>Quote confirmed on<input name={'verified' + term.id} type="date" max={today} required /></label>
            <label>Available supplier capacity<input name={'capacity' + term.id} type="number" min={0} max={1000000} required /></label>
            <label>Manual committed units<input name={'manual' + term.id} type="number" min={0} max={1000000} /></label>
            <label>Confirmed arrival date<input name={'arrival' + term.id} type="date" /></label>
          </>}
        </fieldset>
      })}
      <p className="da-panel-note">Allocation requires observed inventory. {mixedQuotes ? 'Choose quotes in the selected allocation currency.' : !chosen.length ? 'Select at least one saved quote to continue.' : ''}</p>
      <button className="button" type="submit" disabled={busy || !chosen.length || mixedQuotes}>Calculate supplier allocation</button>
    </form>}
    {busy && <p role="status">Loading supplier allocation evidence…</p>}
    {error && <p role="alert">{error}</p>}
    {result && <section aria-label="Supplier allocation results">
      <h3>{statuses[result.status] ?? result.status}</h3>
      {result.reason && <p>{result.reason}</p>}
      {result.history_note && <p>{result.history_note}</p>}
      {result.quoted_total !== undefined && <p>Quoted spend {formatCurrency(Number(result.quoted_total), result.currency)} ·
        Budget remaining {formatCurrency(result.remaining_budget == null ? null : Number(result.remaining_budget), result.currency)} · Projected shortage {formatValue(result.projected_shortage, units)}
        {' '}units (before allocation {formatValue(result.baseline_shortage, units)}) · Confirmed inbound {formatValue(result.confirmed_inbound, units)} units.</p>}
      {result.rows.map(row => <p key={row.term_id}><strong>{row.supplier}</strong> · {units(row.quantity)} units ·
        {row.manual ? ' Manual commitment' : ' Optimized'} · Arrival {row.arrival_date} ({row.arrival_source}) ·
        Quoted total {formatCurrency(Number(row.quoted_total), result.currency)}.</p>)}
      {result.offers.map(row => <p key={row.term_id}>{row.supplier ?? 'Saved quote'} · {row.reason ??
        `Historical OTIF ${row.otif == null ? 'unavailable' : percent(row.otif)} (${row.due_lines ?? 0} due lines).`}
        {row.actual_invoiced_unit_price != null && ` Historical invoiced unit price net of credits, before tax and discounts: ${formatCurrency(Number(row.actual_invoiced_unit_price), result.currency)}.`}</p>)}
    </section>}
  </details>
}
