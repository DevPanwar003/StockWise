import { planningLink, usePlanningContext } from '../ui/planningContext'
import { PlanningContextNote } from '../ui/PlanningContextNote'
import { summaryUnits as units } from '../ui/format'
import { useSession } from '../SessionGate'
import { Fragment, useEffect, useState, type FormEvent } from 'react'
import { Database, Download, ShieldAlert } from 'lucide-react'
import { Link } from 'react-router-dom'
import { InventorySourceNotice, inventorySourceLabel, stockEvidenceLabel, type InventorySource } from '../InventorySourceNotice'
import { percent } from '../demand-analytics/api'
import { JointEvidence, JointSafetyStock, type JointOptions } from '../replenishment/JointSafetyStock'
import { csvCell } from '../csv'
import { saveFile } from '../forecast-studio/api'
import type { Metrics } from '../model-lab/api'
import '../demand-analytics/demand.css'
import './risk.css'

type Provenance = 'observed' | 'estimated' | 'unavailable'
type Sort = 'product' | 'store' | 'stock' | 'forecast' | 'supply' | 'risk' | 'date' | 'health'
interface Row {
  product: string; store: string | null; category: string | null
  stock: { units: number | null; provenance: Provenance; source_date: string | null; source_units: number | null; source_age_days: number | null; reason: string; source_kind?: string; assessment_date?: string }
  forecast_demand: number | null; average_daily_demand: number | null; forecast_days: number
  days_of_supply: number | null; lead_time_demand: number | null; safety_stock: number | null
  reorder_point: number | null; overstock_threshold: number | null; stockout_date: string | null
  stockout_window_complete: boolean
  current_out_of_stock: boolean | null; first_depletion_date: string | null; first_unmet_date: string | null
  temporary_shortage: boolean | null; inbound_note: string | null
  risk: string; risk_label: string; risk_reason: string; action: string; health: number | null
  calibration_days: number; buffer_note: string
  safety_calibration: import('../replenishment/api').SafetyCalibration | null
  forecast_model: { name: string; version: string; origin: string; run_id: string; holdout: Metrics | null; status: string } | null
  forecast_note: string
}

interface Assumptions { version?: number; selection?: { kind: 'pair'; product: string; store: string | null }; joint?: JointOptions | null; lead_days: number; service_level: number; estimate_stock: boolean; scope: string; horizon: 7 | 14 | 30 }
interface Report {
  dataset: ({ version: number; filename: string; as_of: string } & InventorySource) | null
  rows: Row[]; matching_series: number; limited: boolean; max_series: number; assumptions: Assumptions
}

const defaults: Assumptions = { lead_days: 7, service_level: .95, estimate_stock: false, scope: '', horizon: 30 }
const fmt = (value: number | null) => value === null ? '—' : units(value)
const key = (row: Row) => JSON.stringify([row.product, row.store])
const sourceLabels = { observed: 'Observed', estimated: 'Estimated', simulated: 'Simulated', stale: 'Older count', unavailable: 'Unavailable' }
const urgencyOrder = ['stockout', 'below_reorder', 'near_reorder', 'overstock', 'balanced', 'no_demand',
  'buffer_unavailable', 'forecast_unavailable', 'stock_unavailable']
const sortLabels = [
  ['product', 'Product'], ['risk', 'Risk level'], ['store', 'Store'], ['stock', 'Current stock'], ['forecast', 'Predicted demand'],
  ['supply', 'Days of supply'], ['date', 'First depletion'], ['health', 'Health score'],
] as const

function sortValue(row: Row, field: Sort): string | number | null {
  switch (field) {
    case 'stock': return row.stock.units
    case 'forecast': return row.forecast_demand
    case 'supply': return row.days_of_supply
    case 'risk': return urgencyOrder.indexOf(row.risk)
    case 'date': return row.first_depletion_date
    default: return row[field]
  }
}

function exportRows(rows: Row[], report: Report) {
  const columns = ['as_of', 'product', 'store', 'current_stock', 'stock_provenance', 'stock_source_date',
    'forecast_horizon_days', 'forecast_demand', 'average_daily_demand', 'days_supply', 'lead_days', 'service_level', 'lead_time_demand',
    'safety_stock', 'reorder_point', 'stockout_date', 'overstock_threshold', 'risk', 'health_score', 'action', 'model_version', 'forecast_origin', 'inventory_source', 'current_out_of_stock', 'first_depletion_date', 'first_unmet_date', 'temporary_shortage']
  const records = rows.map(row => [
    row.stock.assessment_date ?? report.dataset!.as_of, row.product, row.store, row.stock.units, row.stock.provenance, row.stock.source_date,
    report.assumptions.horizon, row.forecast_demand, row.average_daily_demand, row.days_of_supply, report.assumptions.lead_days,
    report.assumptions.service_level, row.lead_time_demand, row.safety_stock, row.reorder_point, row.stockout_date,
    row.overstock_threshold, row.risk_label, row.health, row.action, row.forecast_model?.version ?? null, row.forecast_model?.origin ?? null,
    inventorySourceLabel(row.stock.source_kind ?? 'embedded'),
    row.current_out_of_stock === null ? null : String(row.current_out_of_stock), row.first_depletion_date, row.first_unmet_date,
    row.temporary_shortage === null ? null : String(row.temporary_shortage),
  ].map(csvCell).join(','))
  saveFile([columns.join(','), ...records].join('\r\n') + '\r\n', 'text/csv;charset=utf-8',
    `stockwise-inventory-risk-${report.dataset!.as_of}.csv`)
}

function Details({ row, horizon, version }: { row: Row; horizon: number; version: number }) {
  const { demo, tenant, can } = useSession()
  const workspace = demo ? 'demo' : tenant
  const scope = { version, product: row.product, store: row.store, origin: row.forecast_model?.origin }
  return <div className="ir-details">
    <div><h3>Stock evidence</h3><p>{row.stock.reason}</p>
      {row.stock.source_date && <p>{row.stock.source_kind === 'ledger' ? 'Reconciled through' : 'Snapshot'} {row.stock.source_date} · {row.stock.source_age_days} days old · {fmt(row.stock.source_units)} units</p>}
      {row.stock.source_kind && row.stock.source_kind !== 'embedded' && <p>{inventorySourceLabel(row.stock.source_kind)}</p>}
      <p>Currently out of stock · {row.current_out_of_stock === null ? 'Unknown' : row.current_out_of_stock ? 'Yes' : 'No'}</p>
      <h3>Stockout timeline</h3>
      <ol className="ir-timeline" aria-label="Stockout timeline">
        {row.stock.assessment_date && <li><strong>Assessment</strong><time dateTime={row.stock.assessment_date}>{row.stock.assessment_date}</time></li>}
        {([['First depletion', row.first_depletion_date], ['First unmet demand', row.first_unmet_date]] as const).map(([label, date]) =>
          <li key={label}><strong>{label}</strong>{date ? <time dateTime={date}>{date}</time>
            : <span>{row.stockout_window_complete ? 'None in window' : 'Unknown'}</span>}</li>)}
      </ol>
      {row.temporary_shortage && <p>Confirmed inbound restores coverage after a temporary shortage.</p>}
      {row.inbound_note && <p>{row.inbound_note}</p>}
      <h3>Forecast evidence</h3><p>{row.forecast_note} · {row.forecast_days} of {horizon} days predicted.</p>
      {(!row.forecast_model || row.forecast_model.status === 'stale') && <Link className="da-text-button" to={planningLink('/forecast-studio', workspace, scope)}>Open Forecast Studio</Link>}
      {row.forecast_model && <p>{row.forecast_model.name} · Origin {row.forecast_model.origin} ·
        Version <code title={row.forecast_model.version}>{row.forecast_model.version.slice(0, 12)}</code>
        {row.forecast_model.holdout ? ` · One-day holdout MAE ${units(row.forecast_model.holdout.mae)}` : ' · Holdout score unavailable'}</p>}
    </div>
    <dl className="ir-values">{[
      ['Average demand/day', row.average_daily_demand], ['Lead-time demand', row.lead_time_demand],
      ['Safety stock', row.safety_stock], ['Reorder point', row.reorder_point], ['Overstock threshold', row.overstock_threshold],
    ].map(([label, value]) => <div key={String(label)}><dt>{label}</dt><dd>{fmt(value as number | null)}</dd></div>)}</dl>
    <div><JointEvidence calibration={row.safety_calibration} /><h3>Why this classification</h3><p>{row.risk_reason}</p><p><strong>{row.safety_calibration?.method === 'empirical' ? 'Empirical safety stock' : row.safety_calibration?.method === 'joint_empirical' ? 'Joint safety stock' : 'Automatic safety stock unavailable'}</strong>
      {row.safety_calibration?.source === 'fixed_origin_model_holdout' && ` · ${row.safety_calibration.horizon} days · ${row.safety_calibration.usable_blocks} non-overlapping holdout windows of ${row.safety_calibration.candidate_windows} candidate windows`}.
      {' '}{row.buffer_note}</p><p>{row.action}</p>
      {can('plan') && <Link to={planningLink('/replenishment', workspace, scope)}>Review a purchase plan for this series</Link>}</div>
  </div>
}

function RiskTable({ report }: { report: Report }) {
  const { can } = useSession()
  const [search, setSearch] = useState('')
  const [risk, setRisk] = useState('')
  const [source, setSource] = useState('')
  const [product, setProduct] = useState('')
  const [store, setStore] = useState('')
  const [sort, setSort] = useState<Sort>('product')
  const [reverse, setReverse] = useState(false)
  const [opened, setOpened] = useState<string | null>(null)
  const labels = [...new Set(report.rows.map(row => row.risk_label))].sort()
  const needle = search.trim().toLowerCase()
  const products = [...new Set(report.rows.map(row => row.product))].sort()
  const stores = [...new Set(report.rows.flatMap(row => row.store === null ? [] : [row.store]))].sort()
  function matchesSource(row: Row) {
    if (!source) return true
    if (row.stock.source_kind === 'simulated') return source === 'simulated'
    if (source === 'stale') return row.stock.units == null && (row.stock.source_age_days ?? 0) > 0
    return row.stock.provenance === source
  }
  const matches = report.rows.filter(row => (!risk || row.risk_label === risk) && matchesSource(row)
    && (!product || row.product === product) && (!store || row.store === store)
    && [row.product, row.store, row.category].some(value => value?.toLowerCase().includes(needle)))
    .sort((a, b) => {
      const left = sortValue(a, sort), right = sortValue(b, sort)
      if (left === null || right === null) return left === right ? 0 : left === null ? 1 : -1
      const order = typeof left === 'number' && typeof right === 'number' ? left - right : String(left).localeCompare(String(right))
      return reverse ? -order : order
    })

  return <section className="panel" aria-labelledby="ir-table">
    <header className="panel-head"><div><h2 id="ir-table">Inventory risk table</h2>
      <p>{matches.length} of {report.rows.length} assessed series · {report.assumptions.lead_days}-day lead time · {percent(report.assumptions.service_level)} target service level</p></div>
      <button type="button" className="button ir-export" disabled={!matches.length || !can('export')} onClick={() => exportRows(matches, report)}>
        <Download size={15} aria-hidden /> Export CSV</button></header>
    <div className="ir-refine">
      <label><span>Search results</span><input value={search} placeholder="Product, store, or category" onChange={event => setSearch(event.target.value)} /></label>
      <label><span>Product</span><select value={product} onChange={event => setProduct(event.target.value)}>
        <option value="">All products</option>{products.map(item => <option key={item}>{item}</option>)}</select></label>
      {stores.length > 0 && <label><span>Store</span><select value={store} onChange={event => setStore(event.target.value)}>
        <option value="">All stores</option>{stores.map(item => <option key={item}>{item}</option>)}</select></label>}
      <label><span>Risk level</span><select value={risk} onChange={event => setRisk(event.target.value)}>
        <option value="">All risk levels</option>{labels.map(label => <option key={label}>{label}</option>)}</select></label>
      <label><span>Stock source</span><select value={source} onChange={event => setSource(event.target.value)}>
        <option value="">All stock sources</option>{Object.entries(sourceLabels).map(([id, label]) => <option value={id} key={id}>{label}</option>)}</select></label>
    </div>
    {matches.length ? <div className="table-scroll da-table ir-table" role="region" aria-label="Inventory risk data" tabIndex={0}>
      <table><thead><tr>{sortLabels.map(([id, label]) => <th scope="col" key={id}
        aria-sort={sort === id ? reverse ? 'descending' : 'ascending' : undefined}>
        <button type="button" onClick={() => { setReverse(sort === id ? !reverse : false); setSort(id) }}>{label}</button>
      </th>)}<th scope="col">Recommended action</th></tr></thead>
        <tbody>{matches.map(row => <Fragment key={key(row)}>
          <tr><th scope="row"><button type="button" className="da-text-button" aria-expanded={opened === key(row)}
            onClick={() => setOpened(opened === key(row) ? null : key(row))}>{row.product}</button></th>
            <td><span className={`ir-pill ir-${row.risk}`}>{row.risk_label}</span></td>
            <td>{row.store ?? '—'}</td><td><strong>{fmt(row.stock.units)}</strong><small>{stockEvidenceLabel(row.stock.units, row.stock.source_kind, row.stock.provenance, row.stock.source_age_days)}</small></td>
            <td>{row.forecast_demand === null ? 'Unavailable' : fmt(row.forecast_demand)}<small>{report.assumptions.horizon} days</small></td>
            <td>{row.average_daily_demand === 0 && row.stock.units !== null ? 'No demand' : fmt(row.days_of_supply)}</td>
            <td>{row.first_depletion_date ??
              (row.current_out_of_stock ? 'Already out of stock' : row.stockout_window_complete ? 'No depletion in window' : 'Unknown')}</td>
            <td>{row.health === null ? '—' : String(Math.round(row.health)) + '/100'}</td><td>{row.action}</td></tr>
          {opened === key(row) && <tr><td colSpan={9}><Details row={row} horizon={report.assumptions.horizon} version={report.dataset!.version} /></td></tr>}
        </Fragment>)}</tbody>
      </table>
    </div> : <p className="da-panel-note">No rows match your current filters.</p>}
    <p className="da-panel-note">Select a product to inspect the stockout timeline and model evidence. Scroll the table for demand, coverage, and suggested actions.</p>
  </section>
}

export default function InventoryRisk() {
  const linked = usePlanningContext()
  const [draft, setDraft] = useState(defaults)
  const [request, setRequest] = useState(defaults)
  const [report, setReport] = useState<Report | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)
  const dataset = report?.dataset

  useEffect(() => {
    const controller = new AbortController()
    void (async () => {
      try {
        const response = await fetch('/api/inventory-risk', { method: 'POST', signal: controller.signal,
          headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(request) })
        const data = response.headers.get('content-type')?.includes('application/json') ? await response.json() : null
        if (!response.ok || !data) throw new Error(typeof data?.detail === 'string' ? data.detail : 'Inventory risk could not be assessed. Check the inputs and try again.')
        if (!controller.signal.aborted) setReport(data)
      } catch (failure) {
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : 'Inventory risk could not be assessed.')
      } finally {
        if (!controller.signal.aborted) setLoading(false)
      }
    })()
    return () => controller.abort()
  }, [request, revision])

  useEffect(() => {
    if (!linked.scope) return
    const { version, product, store } = linked.scope
    const exact = { version, selection: { kind: 'pair' as const, product, store } }
    setDraft(current => ({ ...current, ...exact, scope: '' }))
    setLoading(true)
    setError('')
    setRequest(current => ({ ...current, ...exact, scope: '' }))
  }, [linked.scope])

  function assess(event: FormEvent) {
    event.preventDefault()
    setError('')
    setLoading(true)
    setRequest({ ...draft })
    setRevision(value => value + 1)
  }

  return <div className="demand-analytics inventory-risk">
    <div className="overview-head da-heading"><div><h1>Inventory Risk</h1><p>Assess stockout and overstock exposure using inventory evidence and saved forecasts.</p></div>
      {dataset && <div className="da-version"><Database size={17} aria-hidden /><div>
        <strong>Dataset v{dataset.version} · As of {dataset.as_of}</strong><span title={dataset.filename}>{dataset.filename}</span>
      </div></div>}
    </div>
    <PlanningContextNote scope={draft.selection ? linked.scope : undefined} warning={linked.warning} />
    {draft.selection && dataset && <p><Link to={planningLink('/replenishment', linked.workspace,
      { version: dataset.version, product: draft.selection.product, store: draft.selection.store, origin: report?.rows[0]?.forecast_model?.origin })}>
      Plan purchases for this product and store</Link></p>}
    {dataset && <section className="panel da-filters" aria-labelledby="ir-assumptions">
      <div className="da-filter-heading"><h2 id="ir-assumptions" className="workflow-target">Assessment assumptions</h2></div>
      <form className="ir-form" onSubmit={assess}>
        <label><span>Series scope</span><input maxLength={4096} value={draft.scope} placeholder="All products and stores"
          onChange={event => setDraft({ ...draft, scope: event.target.value, selection: undefined, version: undefined })} /></label>
        <label><span>Supplier lead time (days)</span><input type="number" required min={1} max={30}
          value={Number.isNaN(draft.lead_days) ? '' : draft.lead_days} onChange={event => setDraft({ ...draft, lead_days: event.target.valueAsNumber })} /></label>
        <label><span>Target service level (%)</span><input type="number" required min={50} max={99.9} step={.1}
          value={Number.isNaN(draft.service_level) ? '' : Number((draft.service_level * 100).toFixed(1))}
          onChange={event => setDraft({ ...draft, service_level: event.target.valueAsNumber / 100 })} /></label>
        <JointSafetyStock value={draft.joint ?? null} onChange={joint => setDraft({ ...draft, joint })} />
        <label><span>Forecast horizon</span><select value={draft.horizon} onChange={event =>
          setDraft({ ...draft, horizon: Number(event.target.value) as Assumptions['horizon'] })}>
          <option value={7}>7 days</option><option value={14}>14 days</option><option value={30}>30 days</option>
        </select></label>
        <button type="submit" className="button ir-run" disabled={loading}>Assess risk</button>
        <label className="ir-estimate"><input type="checkbox" disabled={!dataset.inventory_mapped} checked={draft.estimate_stock && dataset.inventory_mapped}
          onChange={event => setDraft({ ...draft, estimate_stock: event.target.checked })} /> Estimate stock from recent snapshots when possible</label>
      </form>
      <p className="ir-note">Assumptions apply to every series. Assessment uses the later of the sales cutoff and the active stock snapshot date.</p>
      <InventorySourceNotice dataset={dataset} className="ir-note" />
    </section>}
    {loading && <p className="da-status" role="status">Assessing inventory risk…</p>}
    {error && <div className="panel da-status da-error" role="alert">{error}
      <button type="button" className="da-text-button" onClick={() => { setError(''); setLoading(true); setRevision(value => value + 1) }}> Retry</button></div>}
    {!loading && !error && report && !dataset && <section className="panel empty">
      <span className="empty-icon"><ShieldAlert size={24} aria-hidden /></span><h2>No active dataset</h2>
      <p>Activate a CSV with inventory snapshots and train forecasts for the series you want to assess.</p>
      <Link className="button" to="/data-center">Open Data Center</Link>
    </section>}
    {!loading && !error && dataset && report && (report.limited ? <section className="panel empty">
      <h2>Narrow the assessment</h2><p>{report.matching_series} series match. Enter a product or store in Series scope to assess up to {report.max_series} at once.</p>
    </section> : <>
      <div className="ir-summary" aria-label="Assessment summary">
        {[['Critical', report.rows.filter(row => row.risk === 'stockout').length],
          ['Overstock', report.rows.filter(row => row.risk === 'overstock').length],
          ['Stock unavailable', report.rows.filter(row => row.stock.units === null).length]].map(([label, count]) =>
          <div className="panel" key={label}><span>{label}</span><strong>{count}</strong></div>)}
      </div>
      <RiskTable report={report} />
    </>)}
    {dataset && <details className="panel ir-method"><summary>Calculation rules and assumptions</summary>
      <dl><div><dt>Stock provenance</dt><dd>Same-day consistent snapshots are observed. Estimated stock subtracts observed sales from a snapshot up to seven days old and assumes no inventory movements other than those sales. Missing or conflicting evidence stays unavailable.</dd></div>
        <div><dt>Demand and coverage</dt><dd>Sum daily forecasts over lead time and over the selected horizon. Days of supply divides stock by average daily demand over the horizon. Depletion is the first day available stock reaches zero after demand. Unmet demand is the first day forecast demand exceeds available stock.</dd></div>
        <div><dt>Safety stock and reorder point</dt><dd>Safety stock uses the upper tail of signed cumulative forecast errors over the supplier lead time, measured in non-overlapping holdout windows. The reorder point adds lead-time demand and safety stock. The overstock rule uses that same lead-time buffer as a policy threshold.</dd></div>
        <div><dt>Risk and health</dt><dd>Depletion within lead time is Critical. Stock at or below reorder point is High. Stock above demand over the longer of the forecast horizon and lead time plus safety stock is Overstock. Stock within one forecast day above reorder point is Medium. Health falls in proportion to the distance outside the reorder and overstock bounds.</dd></div>
        <div><dt>Limits</dt><dd>The nominal service target describes total demand coverage over the lead time. It does not measure historical coverage, earlier stockouts, or fill rate. The timeline includes eligible dated snapshot inbound before demand. Transfer data is unavailable.</dd></div>
      </dl></details>}
  </div>
}
