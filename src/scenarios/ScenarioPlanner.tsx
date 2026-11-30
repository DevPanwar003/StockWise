import { Fragment, useEffect, useState, type FormEvent } from 'react'
import { Database, GitCompareArrows, Save, SlidersHorizontal } from 'lucide-react'
import { Link } from 'react-router-dom'
import { amount, percent, units } from '../demand-analytics/api'
import { useReadOnly } from '../capabilities'
import '../demand-analytics/demand.css'
import './scenario.css'

type Policy = {
  lead_days: string; review_days: string; service_level: string; budget: string
  safety_policy: 'holdout' | 'manual'; manual_safety: string
}
type Saved = { id: string; name: string | null; dataset_version: number; scope: string; created_at: string }
type Metric = {
  key: string; label: string; unit: string
  baseline: { value: number | null; covered: number }; modified: { value: number | null; covered: number }
  difference: number | null
}
type Source = {
  product: string; store: string | null; stock: { units: number | null; provenance: string; source_date: string | null; reason: string }
  model: { name: string; version: string; run_id: string; origin: string } | null; cost: { cents: number | null }
  selling_price: number | null; price_date: string | null; forecast_note: string; forecast: (number | null)[]
}
type Row = Record<string, unknown> & { product: string; store: string | null; reason: string; buffer_note: string; plan_status: string }
type Side = { rows: Row[]; budget: { optimization: string; unpriced_orders: number } }
type SavedPolicy = {
  lead_days: number; review_days: number; service_level: number; budget: string | null
  safety_policy: 'holdout' | 'manual'; manual_safety: number | null
}
type Snapshot = Saved & { result: {
  dataset: { version: number; filename: string; sha256: string; as_of: string }
  engine: string; days: number; comparison: Metric[]; sources: Source[]; baseline: Side; modified: Side
  assumptions: { scope: string; baseline: SavedPolicy; modified: SavedPolicy; demand_pct: number
    promotion_lift_pct: number; discount_pct: number; unit_cost: string | null; estimate_stock: boolean; use_observed_price: boolean }
} }
type Cross = {
  baseline: Saved; modified: Saved; comparison: Metric[]
  policies: { baseline: Snapshot['result']['assumptions']; modified: Snapshot['result']['assumptions'] }
}

const blank: Policy = { lead_days: '', review_days: '', service_level: '95', budget: '', safety_policy: 'holdout', manual_safety: '' }
const fmt = (value: number | null, kind = 'units') => value === null ? '—' : kind === 'currency' ? amount(value) : units(value)
const signed = (value: number | null, kind: string) => value === null ? '—' : (value > 0 ? '+' : '') + fmt(value, kind)

async function request<T>(path: string, body?: object, signal?: AbortSignal): Promise<T> {
  const response = await fetch('/api/scenarios' + path, {
    method: body ? 'POST' : 'GET', signal, body: body ? JSON.stringify(body) : undefined,
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
  })
  const data = response.headers.get('content-type')?.includes('application/json') ? await response.json() : null
  if (!response.ok || !data) {
    const detail = data?.detail
    throw new Error(typeof detail === 'string' ? detail : Array.isArray(detail) && detail[0]?.msg
      ? detail[0].msg : 'The scenario request could not be completed.')
  }
  return data as T
}

function policyPayload(policy: Policy) {
  return { ...policy, lead_days: Number(policy.lead_days), review_days: Number(policy.review_days),
    service_level: Number((Number(policy.service_level) / 100).toFixed(5)), budget: policy.budget || null,
    manual_safety: policy.safety_policy === 'manual' && policy.manual_safety !== '' ? Number(policy.manual_safety) : null }
}

function PolicyForm({ name, policy, change }: { name: string; policy: Policy; change: (next: Policy) => void }) {
  return <fieldset className="sc-policy"><legend>{name}</legend>
    <div className="sc-policy-fields">
      <label><span>{name} lead days</span><input required type="number" min={1} max={30} value={policy.lead_days}
        onChange={event => change({ ...policy, lead_days: event.target.value })} /></label>
      <label><span>{name} review days</span><input required type="number" min={1} max={30} value={policy.review_days}
        onChange={event => change({ ...policy, review_days: event.target.value })} /></label>
      <label><span>{name} service target (%)</span><input required type="number" min={50} max={99.9} step=".1" value={policy.service_level}
        onChange={event => change({ ...policy, service_level: event.target.value })} /></label>
      <label><span>{name} budget</span><input type="number" min={0} max={1_000_000_000} step=".01" placeholder="No budget" value={policy.budget}
        onChange={event => change({ ...policy, budget: event.target.value })} /></label>
      <label><span>{name} safety stock policy</span><select value={policy.safety_policy}
        onChange={event => change({ ...policy, safety_policy: event.target.value === 'manual' ? 'manual' : 'holdout' })}>
        <option value="holdout">Estimate from holdout errors</option><option value="manual">Manual units</option></select></label>
      {policy.safety_policy === 'manual' && <label><span>{name} manual safety units</span><input required type="number" min={0} max={1_000_000} step="any"
        value={policy.manual_safety} onChange={event => change({ ...policy, manual_safety: event.target.value })} /></label>}
    </div>
  </fieldset>
}

function Comparison({ rows, left = 'Baseline', right = 'Modified' }: { rows: Metric[]; left?: string; right?: string }) {
  return <div className="table-scroll da-table sc-table" role="region" aria-label="Scenario comparison data" tabIndex={0}>
    <table><thead><tr><th scope="col">Metric · 30-day simulation</th><th scope="col">{left}</th><th scope="col">{right}</th><th scope="col">Difference</th></tr></thead>
      <tbody>{rows.map(row => <tr key={row.key}><th scope="row">{row.label}</th>
        <td>{fmt(row.baseline.value, row.unit)}{row.baseline.value === null && <small>{row.baseline.covered} series supported</small>}</td>
        <td>{fmt(row.modified.value, row.unit)}{row.modified.value === null && <small>{row.modified.covered} series supported</small>}</td>
        <td className="sc-delta">{signed(row.difference, row.unit)}</td></tr>)}</tbody></table>
  </div>
}

function PolicySummary({ policy, title }: { policy: SavedPolicy; title: string }) {
  return <div><strong>{title}</strong><p>{policy.lead_days}-day lead · {policy.review_days}-day review · {percent(policy.service_level)} service target</p>
    <p>{policy.safety_policy === 'manual' ? `Manual buffer ${policy.manual_safety} units` : 'Statistical holdout buffer'}
      {' · '}{policy.budget === null ? 'No budget' : `Budget ${amount(Number(policy.budget))}`}</p></div>
}

const rowMeasures = [
  ['forecast_units', 'Forecast units'], ['lead_time_demand', 'Lead demand'], ['safety_stock', 'Protection safety stock'],
  ['ending_inventory', 'Closing inventory'], ['missed_units', 'Unmet units'], ['first_unmet_day', 'First unmet day'],
  ['suggested_order', 'Suggested order'], ['planned_order', 'Planned order'], ['purchase_cost', 'Purchase cost'],
  ['potential_revenue', 'Potential gross revenue'],
] as const

function Evidence({ snapshot }: { snapshot: Snapshot }) {
  const [open, setOpen] = useState<number | null>(null)
  const result = snapshot.result
  function value(row: Row, key: string) {
    const item = row[key]
    return typeof item === 'number' ? fmt(item, key === 'purchase_cost' || key === 'potential_revenue' ? 'currency' : 'units') : '—'
  }
  return <details className="panel sc-evidence"><summary>Inspect series inputs and outcomes</summary>
    <p className="sc-note">Dataset v{result.dataset.version} · As of {result.dataset.as_of} · Calculation version {result.engine}</p>
    <p className="sc-note">Dataset SHA-256 <code>{result.dataset.sha256}</code></p>
    <div className="table-scroll da-table sc-table" role="region" aria-label="Scenario series evidence" tabIndex={0}>
      <table><thead><tr><th scope="col">Product</th><th scope="col">Store</th><th scope="col">Starting stock</th><th scope="col">Saved model</th></tr></thead>
        <tbody>{result.sources.map((row, index) => <Fragment key={JSON.stringify([row.product, row.store])}>
          <tr><th scope="row"><button className="da-text-button" aria-expanded={open === index} type="button"
            onClick={() => setOpen(open === index ? null : index)}>{row.product}</button></th><td>{row.store ?? '—'}</td>
            <td>{fmt(row.stock.units)} <small>{row.stock.provenance}</small></td><td>{row.model?.name ?? 'Unavailable'}</td></tr>
          {open === index && <tr><td colSpan={4}><div className="sc-source">
            <p>{row.stock.reason} Source date {row.stock.source_date ?? 'unavailable'}.</p>
            <p>{row.forecast_note} {row.model && <>Origin {row.model.origin}. Artifact <code>{row.model.version}</code>.</>}</p>
            <p>Quoted cost · {row.cost.cents === null ? '—' : amount(row.cost.cents / 100)} · Selling price {fmt(row.selling_price, 'currency')} · {row.price_date ?? 'No price date'}</p>
            <table><thead><tr><th scope="col">Outcome</th><th scope="col">Baseline</th><th scope="col">Modified</th></tr></thead>
              <tbody>{rowMeasures.map(([key, label]) => <tr key={key}><th scope="row">{label}</th>
                <td>{value(result.baseline.rows[index], key)}</td><td>{value(result.modified.rows[index], key)}</td></tr>)}
                {(['plan_status', 'reason', 'buffer_note'] as const).map(key => <tr key={key}><th scope="row">
                  {key === 'plan_status' ? 'Plan decision' : key === 'reason' ? 'Recommendation reason' : 'Safety-stock evidence'}
                </th><td>{String(result.baseline.rows[index][key])}</td><td>{String(result.modified.rows[index][key])}</td></tr>)}</tbody>
            </table>
            <details><summary>Source forecast, first 30 days</summary>
              <p>{row.forecast.slice(0, 30).map((point, day) => `${day + 1}: ${fmt(point)}`).join(' · ') || 'Forecast unavailable'}</p>
            </details>
          </div></td></tr>}
        </Fragment>)}</tbody>
      </table>
    </div>
  </details>
}

export default function ScenarioPlanner() {
  const readOnly = useReadOnly()
  const [catalog, setCatalog] = useState<{ dataset: { version: number; filename: string } | null; saved: Saved[] } | null>(null)
  const [catalogError, setCatalogError] = useState('')
  const [revision, setRevision] = useState(0)
  const [baseline, setBaseline] = useState(blank)
  const [modified, setModified] = useState(blank)
  const [scope, setScope] = useState('')
  const [demand, setDemand] = useState('0')
  const [lift, setLift] = useState('0')
  const [discount, setDiscount] = useState('0')
  const [quote, setQuote] = useState('')
  const [estimate, setEstimate] = useState(false)
  const [price, setPrice] = useState(false)
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null)
  const [dirty, setDirty] = useState(false)
  const [name, setName] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [leftId, setLeftId] = useState('')
  const [rightId, setRightId] = useState('')
  const [cross, setCross] = useState<Cross | null>(null)
  const dataset = catalog?.dataset

  useEffect(() => {
    const controller = new AbortController()
    void request<NonNullable<typeof catalog>>('', undefined, controller.signal).then(data => {
      if (!controller.signal.aborted) { setCatalog(data); setCatalogError('') }
    }).catch((failure: Error) => { if (!controller.signal.aborted) setCatalogError(failure.message) })
    return () => controller.abort()
  }, [revision])

  async function action(work: () => Promise<void>) {
    if (busy) return
    setBusy(true)
    setError('')
    try { await work() } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'The scenario action failed.')
    } finally { setBusy(false) }
  }

  function simulate(event: FormEvent) {
    event.preventDefault()
    if (!dataset) return
    void action(async () => {
      const result = await request<Snapshot>('/simulate', {
        version: dataset.version, scope, baseline: policyPayload(baseline), modified: policyPayload(modified),
        demand_pct: Number(demand), promotion_lift_pct: Number(lift), discount_pct: Number(discount),
        unit_cost: quote || null, estimate_stock: estimate, use_observed_price: price,
      })
      setSnapshot(result); setDirty(false); setName('')
    })
  }

  function save(event: FormEvent) {
    event.preventDefault()
    if (!snapshot || dirty || snapshot.name || !name.trim()) return
    void action(async () => {
      const saved = await request<Saved>('/' + snapshot.id + '/save', { name })
      setSnapshot({ ...snapshot, ...saved }); setRevision(value => value + 1)
    })
  }

  function savedCompare() {
    setCross(null)
    void action(async () => setCross(await request<Cross>('/compare', { baseline_id: leftId, modified_id: rightId })))
  }

  const result = snapshot?.result
  return <div className="demand-analytics scenario-planner">
    <div className="overview-head da-heading"><div><h1>Scenario Planner</h1><p>Compare demand, inventory, and purchase decisions under explicit assumptions.</p></div>
      {dataset && <div className="da-version"><Database size={17} aria-hidden /><div>
        <strong>Active dataset · v{dataset.version}</strong><span title={dataset.filename}>{dataset.filename}</span></div></div>}
    </div>
    {!catalog && !catalogError && <p className="da-status" role="status">Loading scenario workspace…</p>}
    {catalogError && <p className="da-status da-error" role="alert">{catalogError}
      <button type="button" className="da-text-button" onClick={() => setRevision(value => value + 1)}> Retry</button></p>}
    {catalog && !dataset && <section className="panel empty"><span className="empty-icon"><SlidersHorizontal size={24} aria-hidden /></span>
      <h2>No active dataset</h2><p>Activate an inventory dataset and train forecasts to simulate future scenarios.</p><Link className="button" to="/data-center">Open Data Center</Link></section>}
    {dataset && <form onSubmit={simulate} className="panel sc-form" onChange={() => setDirty(true)}>
      <header className="panel-head"><div><h2>Scenario assumptions</h2><p>Both sides use the same starting stock and saved model forecast.</p></div></header>
      <fieldset disabled={busy} className="sc-editor">
        <div className="sc-shared">
          <label><span>Series scope</span><input maxLength={4096} value={scope} placeholder="All products and stores" onChange={event => setScope(event.target.value)} /></label>
          <label><span>Quoted unit cost (optional)</span><input type="number" min={0} max={100000} step=".01" value={quote}
            placeholder="No supplier quote" onChange={event => setQuote(event.target.value)} /></label>
        </div>
        <p className="sc-note">A quoted cost applies to each matching series. Costs and budgets use one planning currency.</p>
        <div className="sc-options">
          <label><input type="checkbox" checked={estimate} onChange={event => setEstimate(event.target.checked)} /> Use eligible stock estimates</label>
          <label><input type="checkbox" checked={price} onChange={event => setPrice(event.target.checked)} /> Estimate revenue using observed selling prices</label>
        </div>
        <div className="sc-policy-grid">
          <PolicyForm name="Baseline" policy={baseline} change={setBaseline} />
          <PolicyForm name="Modified" policy={modified} change={setModified} />
        </div>
        <button type="button" className="da-text-button" onClick={() => { setModified({ ...baseline }); setDirty(true) }}>Copy baseline policy to modified</button>
        <div className="sc-shared sc-shocks">
          <label><span>Demand adjustment (%)</span><input type="number" required min={-100} max={500} step=".1" value={demand}
            onChange={event => setDemand(event.target.value)} /></label>
          <label><span>Assumed promotion lift (%)</span><input type="number" required min={-100} max={500} step=".1" value={lift}
            onChange={event => setLift(event.target.value)} /></label>
          <label><span>Selling-price discount (%)</span><input type="number" required min={0} max={100} step=".1" value={discount}
            onChange={event => setDiscount(event.target.value)} /></label>
        </div>
        <p className="sc-note">Demand adjustment and promotion lift multiply the forecast. Discount changes only the assumed selling price. Enter promotion lift separately as a scenario assumption.</p>
        <button type="submit" className="button sc-submit"><GitCompareArrows size={16} aria-hidden /> Run comparison</button>
      </fieldset>
    </form>}
    {busy && <p className="da-status" role="status">Processing the scenario…</p>}
    {error && <p className="da-status da-error" role="alert">{error}</p>}
    {snapshot && result && <div className="sc-results">
      <section className="panel" aria-labelledby="sc-comparison">
        <header className="panel-head"><div><h2 id="sc-comparison">{snapshot.name ?? 'Baseline versus modified'}</h2>
          <p>Dataset v{result.dataset.version} · As of {result.dataset.as_of} · {result.sources.length} series</p></div></header>
        <div className="sc-policy-summary">
          <PolicySummary title="Baseline" policy={result.assumptions.baseline} />
          <PolicySummary title="Modified" policy={result.assumptions.modified} />
        </div>
        <Comparison rows={result.comparison} />
        <p className="da-panel-note">Modified demand {result.assumptions.demand_pct}% · Assumed promotion lift {result.assumptions.promotion_lift_pct}% · Selling-price discount {result.assumptions.discount_pct}%</p>
        <p className="da-panel-note">Budget solver · Baseline {result.baseline.budget.optimization.replaceAll('_', ' ')} · Modified {result.modified.budget.optimization.replaceAll('_', ' ')}.
          Portfolio values require evidence for every series. Service targets and statistical buffers are planning estimates.</p>
      </section>
      <Evidence key={snapshot.id} snapshot={snapshot} />
      {!readOnly && !snapshot.name && <form onSubmit={save} className="panel sc-save">
        <label><span>Scenario name</span><input required maxLength={120} value={name} onChange={event => setName(event.target.value)} /></label>
        <button className="button sc-submit" type="submit" disabled={busy || dirty}><Save size={15} aria-hidden /> Save scenario</button>
        {dirty && <p className="sc-note">Run the changed inputs before saving.</p>}
      </form>}
    </div>}
    {!!catalog?.saved.length && <section className="panel" aria-labelledby="sc-saved">
      <header className="panel-head"><div><h2 id="sc-saved">Saved scenarios</h2><p>Open an immutable result or compare two saved modified policies on the same evidence.</p></div></header>
      <div className="table-scroll da-table sc-table" role="region" aria-label="Saved scenario list" tabIndex={0}>
        <table><thead><tr><th scope="col">Scenario</th><th scope="col">Dataset</th><th scope="col">Scope</th><th scope="col">Created</th><th scope="col">Action</th></tr></thead>
          <tbody>{catalog.saved.map(item => <tr key={item.id}><th scope="row">{item.name}</th><td>v{item.dataset_version}</td><td>{item.scope || 'All series'}</td>
            <td>{new Date(item.created_at).toLocaleString()}</td><td><button type="button" className="da-text-button" disabled={busy} aria-label={`Open ${item.name}`}
              onClick={() => void action(async () => setSnapshot(await request<Snapshot>('/' + item.id)))}>Open</button></td></tr>)}</tbody>
        </table>
      </div>
      <div className="sc-cross">
        <label><span>Saved comparison baseline</span><select value={leftId} onChange={event => { setLeftId(event.target.value); setCross(null) }}>
          <option value="">Choose a scenario</option>{catalog.saved.map(item => <option key={item.id} value={item.id}>{item.name} · v{item.dataset_version}</option>)}</select></label>
        <label><span>Saved comparison modified</span><select value={rightId} onChange={event => { setRightId(event.target.value); setCross(null) }}>
          <option value="">Choose a scenario</option>{catalog.saved.map(item => <option key={item.id} value={item.id}>{item.name} · v{item.dataset_version}</option>)}</select></label>
        <button type="button" className="button sc-submit" disabled={busy || !leftId || !rightId || leftId === rightId} onClick={savedCompare}>Compare saved</button>
      </div>
      {cross && <><h3 className="sc-cross-title">Saved scenario comparison</h3>
        <div className="sc-policy-summary">
          <PolicySummary title={cross.baseline.name ?? 'Baseline'} policy={cross.policies.baseline.modified} />
          <PolicySummary title={cross.modified.name ?? 'Modified'} policy={cross.policies.modified.modified} />
        </div>
        <div className="sc-policy-summary">
          {[cross.policies.baseline, cross.policies.modified].map((policy, index) => <div key={index}>
            Demand {policy.demand_pct}% · Promotion lift {policy.promotion_lift_pct}% · Discount {policy.discount_pct}%
          </div>)}
        </div>
        <Comparison rows={cross.comparison} left={cross.baseline.name ?? 'Baseline'} right={cross.modified.name ?? 'Modified'} /></>}
    </section>}
    <details className="panel sc-evidence"><summary>Calculation methods and limitations</summary>
      <ul className="sc-methods">
        <li><strong>Model-based input</strong> The verified artifact supplies the same fixed-origin demand forecast to both scenarios.</li>
        <li><strong>Statistical estimate</strong> The holdout-based buffer uses screened one-day forecast errors, period length, and the service target. Proportional demand shocks also scale error magnitudes. Manual buffers replace this estimate.</li>
        <li><strong>Planner assumptions</strong> Demand adjustment, promotion lift, discount, lead time, review period, cost, and budget are hypothetical inputs. Promotion lift is a planner assumption and supplies no causal evidence about discounts.</li>
        <li><strong>Mathematical simulation</strong> Over 30 days, demand consumes available units and a planned order arrives after the lead-time day. The simulation counts unmet demand as missed sales. Inbound orders and transfers are outside the calculation.</li>
        <li><strong>Revenue</strong> When enabled and priced, simulated units sold multiply by the latest eligible observed selling price and the modified discount. Gross revenue excludes taxes, returns, and margin effects.</li>
      </ul>
    </details>
  </div>
}



