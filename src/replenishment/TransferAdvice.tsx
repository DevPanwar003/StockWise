import { formatCurrency } from '../ui/format'
import { CurrencySelect } from '../ui/CurrencySelect'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { units } from '../demand-analytics/api'
import type { Inputs } from './api'

type Recommendation = {
  donor: string; recipient: string; quantity: number; arrival_date: string; purchase_arrival_date: string | null
  donor_after_dispatch: number; donor_minimum_balance: number; donor_reserve: number
  recipient_unmet_before: number; recipient_unmet_after: number; unmet_reduction: number; reserve_gap_reduction: number
  purchase_unmet: number | null; transfer_cost: string | null; purchase_cost: string | null; estimated_savings: string | null
}
type Report = {
  product: string; as_of: string; currency: string | null; horizon: number; rows: Recommendation[]
  sites: { store: string; reason: string | null; inbound_note?: string | null; reserve?: number | null;
    reserve_source?: string; stock: { source_kind?: string } }[]
}

export function TransferAdvice({ version, product = '', plannerInputs }: {
  version: number; product?: string; plannerInputs?: Record<string, Inputs>
}) {
  const [routes, setRoutes] = useState([0])
  const next = useRef(1)
  const active = useRef<AbortController | null>(null)
  const [report, setReport] = useState<Report | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => () => active.current?.abort(), [])
  useEffect(() => { active.current?.abort(); setReport(null); setError(''); setBusy(false) }, [plannerInputs])
  function reset() {
    active.current?.abort(); setBusy(false); setReport(null); setError('')
  }

  async function calculate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    reset()
    const data = new FormData(event.currentTarget)
    const selectedProduct = String(data.get('product'))
    const reserves = new Map<string, number>()
    const route = routes.map(id => {
      const field = (name: string) => String(data.get(name + id) ?? '')
      return { donor: field('donor'), recipient: field('recipient'), transit_days: Number(field('transit')),
        capacity: Number(field('capacity')), minimum: Number(field('minimum')),
        purchase_days: field('purchaseDay') ? Number(field('purchaseDay')) : null,
        purchase_unit_cost: field('purchaseCost') || null, transfer_unit_cost: field('transferCost') || null }
    })
    for (const [index, row] of route.entries()) {
      for (const role of ['donor', 'recipient'] as const) {
        const store = row[role]
        const manual = plannerInputs?.[JSON.stringify([selectedProduct, store])]?.safety_stock
        const typed = String(data.get(role + 'Reserve' + routes[index]) ?? '')
        if (manual && typed && Number(manual) !== Number(typed)) {
          setError('The entered reserve conflicts with the manual purchase-planner reserve for ' + store + '.')
          return
        }
        const input = manual || typed
        if (!input) continue
        if (reserves.has(store) && reserves.get(store) !== Number(input)) {
          setError('Enter one consistent manual reserve for ' + store + '.')
          return
        }
        reserves.set(store, Number(input))
      }
    }
    const controller = new AbortController()
    active.current = controller
    setBusy(true)
    try {
      const response = await fetch('/api/stock-transfers', { method: 'POST', signal: controller.signal,
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({
          version, product: selectedProduct, confirms_same_each: data.has('each'), horizon: Number(data.get('horizon')),
          currency: data.get('currency') || null, routes: route, reserves: Object.fromEntries(reserves),
        }) })
      const result = await response.json()
      if (!response.ok) throw Error(typeof result.detail === 'string' ? result.detail :
        result.detail?.message ?? result.detail?.[0]?.msg ?? 'Transfer advice could not be calculated.')
      if (!controller.signal.aborted) setReport(result)
    } catch (cause) {
      if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : 'Transfer advice could not be calculated.')
    } finally {
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  return <details className="panel rp-rules">
    <summary>Inter-store transfer advice</summary>
    <p className="da-panel-note">Compare explicit store routes using the active inventory and verified forecasts. Advice leaves purchase plans and inventory unchanged.
      Only confirmed inbound is counted. Blank reserves use verified calibration at a 95% target where available.</p>
    <form onSubmit={calculate} onChange={reset}>
      <div className="ins-class-controls">
        <label>Transfer product ID<input name="product" required maxLength={4096} defaultValue={product} /></label>
        <label>Transfer analysis horizon<select name="horizon" defaultValue="14"><option value="7">7 days</option>
          <option value="14">14 days</option><option value="30">30 days</option></select></label>
        <label>Transfer comparison currency<CurrencySelect name="currency" /></label>
        <label><span><input name="each" required type="checkbox" /> These exact store mappings share the same product and each unit</span></label>
      </div>
      {routes.map((id, index) => <fieldset key={id} className="ins-class-controls">
        <legend>Transfer route {index + 1}</legend>
        <label>Donor store ID<input name={'donor' + id} required maxLength={4096} /></label>
        <label>Recipient store ID<input name={'recipient' + id} required maxLength={4096} /></label>
        <label>Transit days<input name={'transit' + id} type="number" min={1} max={60} required /></label>
        <label>Transfer capacity<input name={'capacity' + id} type="number" min={1} max={1000000} required /></label>
        <label>Minimum transfer quantity<input name={'minimum' + id} type="number" min={1} max={1000000} required /></label>
        <label>Donor reserve override<input name={'donorReserve' + id} type="number" min={0} max={1000000} /></label>
        <label>Recipient reserve override<input name={'recipientReserve' + id} type="number" min={0} max={1000000} /></label>
        <label>Transfer cost per unit<input name={'transferCost' + id} type="number" min={0} max={100000} step=".001" /></label>
        <label>Quoted purchase cost per unit<input name={'purchaseCost' + id} type="number" min={0} max={100000} step=".001" /></label>
        <label>Purchase arrival day<input name={'purchaseDay' + id} type="number" min={1} max={60} /></label>
        {routes.length > 1 && <button type="button" className="da-text-button" onClick={() => {
          reset(); setRoutes(rows => rows.filter(key => key !== id))
        }}>Remove route {index + 1}</button>}
      </fieldset>)}
      <p className="da-panel-note">Arrival days start the day after assessment. Compare purchase quotes applicable to the same units and currency.
        Recommendations require observed inventory. Cost estimates exclude donor inventory value and unentered charges.</p>
      <button className="da-text-button" type="button" disabled={routes.length >= 20} onClick={() => {
        reset(); const id = next.current++; setRoutes(rows => [...rows, id])
      }}>Add transfer route</button>
      <button className="button" type="submit" disabled={busy}>Evaluate transfers</button>
    </form>
    {busy && <p role="status">Checking transfer evidence…</p>}
    {error && <p role="alert">{error}</p>}
    {report && <TransferResults report={report} />}
  </details>
}

function TransferResults({ report }: { report: Report }) {
  const cost = (value: string | null) => formatCurrency(value === null ? null : Number(value), report.currency)
  return <section aria-label="Transfer recommendations">
    <p className="da-panel-note">{report.product} · {report.as_of} · {report.horizon}-day projection</p>
    {report.sites.map(site => <p className="da-panel-note" key={site.store}><strong>{site.store}</strong> · {site.reason ??
      `${site.reserve_source} reserve ${units(site.reserve ?? 0)} units · ${site.stock.source_kind === 'ledger' ? 'Ledger inventory' : 'Snapshot inventory'}`}
      {site.inbound_note && ' · ' + site.inbound_note}</p>)}
    {!report.rows.length && <p>No feasible routes improve projected shortage or reserve coverage.</p>}
    {report.rows.map(row => <div className="da-panel-note" key={JSON.stringify([row.donor, row.recipient])}>
      <strong>{row.donor} → {row.recipient} · {units(row.quantity)} units arriving {row.arrival_date}</strong>
      <p>Donor stock after dispatch {units(row.donor_after_dispatch)} · Projected low {units(row.donor_minimum_balance)} ·
        Reserve {units(row.donor_reserve)} units. Recipient unmet demand {units(row.recipient_unmet_before)} → {units(row.recipient_unmet_after)} ·
        Reserve gap reduced by {units(row.reserve_gap_reduction)} units.</p>
      <p>Transfer {cost(row.transfer_cost)} · Same-quantity purchase {cost(row.purchase_cost)}
        {row.purchase_arrival_date && ' arriving ' + row.purchase_arrival_date} ·
        Purchase unmet demand {row.purchase_unmet === null ? 'unavailable' : units(row.purchase_unmet)} · Estimated savings {cost(row.estimated_savings)}.</p>
    </div>)}
  </section>
}
