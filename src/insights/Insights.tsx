import { useEffect, useState } from 'react'
import { Activity, Database, Lightbulb, RefreshCw } from 'lucide-react'
import { Link } from 'react-router-dom'
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { compact, dayLabel, percent, units, type Filters } from '../demand-analytics/api'
import { FacetFilter } from '../demand-analytics/FacetFilter'
import { modelKey, request as forecastRequest, type Choices, type Dataset, type Model } from '../forecast-studio/api'
import { TransferAdvice } from '../replenishment/TransferAdvice'
import { SupplierManagement } from './SupplierManagement'
import { useSession } from '../SessionGate'
import { useReadOnly } from '../capabilities'
import { InventoryClassification } from './InventoryClassification'
import type { Metrics, Point, Window } from '../model-lab/api'
import '../demand-analytics/demand.css'
import './insights.css'

interface Finding {
  key: string; title: string; observation: string; rule: string; limitations: string
  evidence: { label: string; value: string | number | null }[]
}
interface Report {
  start: string; end: string; findings: Finding[]
  summary: { units: number; days: number; mean: number | null; records: number; products: number; stores: number }
}
interface Explanation {
  product: string; store: string | null; model: Model; target_date: string; cutoff: string; method: string
  prediction: number | null; base: number | null; raw: number | null; adjustment: number | null
  local: { key: string; label: string; value: number | boolean; contribution: number; imputed: boolean }[]
  global: { key: string; label: string; importance: number }[]
  local_note: string; global_note: string
  reference: { start: string; end: string; count: number }
  context: { recent_days: number; recent_mean: number; difference: number | null }
  holdout: { window: Window; metrics: Metrics | null; points: Point[]; largest_error: (Point & { error: number }) | null; note: string | null }
}

const periods = [90, 180, 365] as const
const fmt = (value: number | null) => value === null ? '—' : units(value)
const signed = (value: number | null) => value === null ? '—' : value > 0 ? '+' + units(value) : units(value)

async function request<T>(path: string, signal: AbortSignal, body?: object): Promise<T> {
  const response = await fetch('/api/insights' + path, {
    signal, method: body ? 'POST' : 'GET', body: body ? JSON.stringify(body) : undefined,
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
  })
  const data = response.headers.get('content-type')?.includes('application/json') ? await response.json() : null
  if (!response.ok || !data) throw new Error(typeof data?.detail === 'string' ? data.detail : 'Insights could not load for this selection.')
  return data as T
}

function FindingCard({ finding }: { finding: Finding }) {
  return <article className="panel ins-finding">
    <header><Lightbulb size={17} aria-hidden /><h3>{finding.title}</h3></header>
    <p>{finding.observation}</p>
    <details><summary>Evidence, rule, and limitations</summary>
      <dl>{finding.evidence.map(item => <div key={item.label}><dt>{item.label}</dt><dd>
        {typeof item.value === 'number' ? item.label.toLowerCase().includes('p value') && item.value < .0001
          ? item.value.toExponential(3) : units(item.value) : item.value ?? '—'}
      </dd></div>)}</dl>
      <p><strong>Rule</strong> {finding.rule}</p><p><strong>Limitations</strong> {finding.limitations}</p>
    </details>
  </article>
}

function Backtest({ data }: { data: Explanation['holdout'] }) {
  return <section className="panel" aria-labelledby="ins-holdout">
    <header className="panel-head"><div><h2 id="ins-holdout">Actual versus forecast</h2>
      <p>One-day rolling holdout · {data.window.start} to {data.window.end} · separate from the next-day prediction</p></div></header>
    {data.metrics && <dl className="ins-metrics">
      <div><dt>MAE</dt><dd>{units(data.metrics.mae)}</dd></div>
      <div><dt>RMSE</dt><dd>{units(data.metrics.rmse)}</dd></div>
      <div><dt>WAPE</dt><dd>{data.metrics.wape === null ? '—' : percent(data.metrics.wape)}</dd></div>
      <div><dt>Bias · forecast minus actual</dt><dd>{signed(data.metrics.bias)}</dd></div>
    </dl>}
    {data.note && <p className="da-panel-note">{data.note}</p>}
    {data.largest_error && <p className="da-panel-note">Largest available error · {data.largest_error.date} · {signed(data.largest_error.error)} units</p>}
    {data.points.length > 0 ? <>
      <div className="ins-legend"><span>Observed units</span><span>Saved holdout prediction</span></div>
      <div className="da-chart">
        <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 400, height: 245 }}>
          <LineChart data={data.points} accessibilityLayer margin={{ top: 10, right: 18, bottom: 0, left: 0 }}>
            <CartesianGrid vertical={false} stroke="var(--border)" strokeDasharray="4 5" />
            <XAxis dataKey="date" stroke="var(--muted)" minTickGap={24} tick={{ fontSize: 11 }} tickFormatter={value => String(value).slice(5)} />
            <YAxis width={48} stroke="var(--muted)" tick={{ fontSize: 11 }} tickFormatter={compact} />
            <Tooltip contentStyle={{ background: 'var(--surface)', border: '1px solid var(--border)' }}
              labelFormatter={value => dayLabel(String(value))} formatter={value => units(Number(value))} />
            <Line name="Actual units" dataKey="actual" stroke="var(--chart-prior)" strokeWidth={2}
              dot={{ r: 2 }} isAnimationActive={false} />
            <Line name="Predicted units" dataKey="forecast" stroke="var(--accent)" strokeWidth={2}
              connectNulls={false} dot={{ r: 2 }} isAnimationActive={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>
      <details className="da-table-details"><summary>Inspect holdout data</summary>
        <div className="table-scroll da-table" role="region" aria-label="Holdout evidence" tabIndex={0}>
          <table><thead><tr><th scope="col">Date</th><th scope="col">Actual</th><th scope="col">Forecast</th></tr></thead>
            <tbody>{data.points.map(point => <tr key={point.date}><th scope="row">{point.date}</th>
              <td>{units(point.actual)}</td><td>{fmt(point.forecast)}</td></tr>)}</tbody></table>
        </div>
      </details>
    </> : <p className="da-panel-note">Holdout comparisons are unavailable for this run.</p>}
  </section>
}

function ModelEvidence({ data }: { data: Explanation }) {
  return <div className="ins-results">
    <section className="panel" aria-labelledby="ins-prediction">
      <header className="panel-head"><div><h2 id="ins-prediction">Next-day prediction explained</h2>
        <p>{data.product}{data.store !== null ? ' · ' + data.store : ''} · Target {data.target_date} · Cutoff {data.cutoff}</p></div>
        <span className="ins-tag">{data.method}</span></header>
      <p className="ins-model-meta">{data.model.name} · Artifact <code title={data.model.artifact_version}>{data.model.artifact_version.slice(0, 12)}</code></p>
      <dl className="ins-metrics">
        <div><dt>Predicted units</dt><dd>{fmt(data.prediction)}</dd></div>
        <div><dt>Attribution base</dt><dd>{fmt(data.base)}</dd></div>
        <div><dt>Raw additive output</dt><dd>{fmt(data.raw)}</dd></div>
        <div><dt>Nonnegative floor adjustment</dt><dd>{signed(data.adjustment)}</dd></div>
      </dl>
      <p className="da-panel-note">{data.local_note}</p>
      <p className="da-panel-note">Forecast context · {fmt(data.context.recent_mean)} units per observed day across {data.context.recent_days} observations in the last 28 days.
        {data.context.difference !== null && ` The forecast differs from that mean by ${signed(data.context.difference)} units.`}
        {' '}This comparison describes magnitude.
      </p>
      {data.local.length > 0 ? <div className="table-scroll da-table ins-table" role="region" aria-label="Local feature contributions" tabIndex={0}>
        <table><thead><tr><th scope="col">Feature</th><th scope="col">Model input</th><th scope="col">Contribution</th></tr></thead>
          <tbody>{data.local.map(item => <tr key={item.key}><th scope="row">{item.label}</th>
            <td>{typeof item.value === 'boolean' ? item.value ? 'Yes' : 'No' : units(item.value)}{item.imputed && ' · imputed'}</td>
            <td className={item.contribution > 0 ? 'ins-up' : 'ins-down'}>{signed(item.contribution)} units</td></tr>)}</tbody></table>
      </div> : <p className="da-panel-note">No nonzero local feature contributions are available.</p>}
    </section>
    <section className="panel" aria-labelledby="ins-global">
      <header className="panel-head"><div><h2 id="ins-global">Global feature importance</h2>
        {data.global.length > 0 && <p>{data.reference.count} historical feature rows · {data.reference.start} to {data.reference.end}</p>}</div></header>
      <p className="da-panel-note">{data.global_note}</p>
      {data.global.length > 0 && <div className="table-scroll da-table ins-table" role="region" aria-label="Global feature importance data" tabIndex={0}>
        <table><thead><tr><th scope="col">Feature</th><th scope="col">Mean absolute contribution</th></tr></thead>
          <tbody>{data.global.map(item => <tr key={item.key}><th scope="row">{item.label}</th><td>{units(item.importance)} units</td></tr>)}</tbody></table>
      </div>}
    </section>
    <Backtest data={data.holdout} />
  </div>
}

export default function Insights() {
  const [dataset, setDataset] = useState<Dataset | null>(null)
  const [ready, setReady] = useState(false)
  const [catalogError, setCatalogError] = useState('')
  const [filters, setFilters] = useState<Filters>({})
  const [days, setDays] = useState<(typeof periods)[number]>(90)
  const [revision, setRevision] = useState(0)
  const [report, setReport] = useState<Report | null>(null)
  const [reportError, setReportError] = useState('')
  const [choices, setChoices] = useState<Choices | null>(null)
  const [choiceKey, setChoiceKey] = useState('')
  const [modelError, setModelError] = useState('')
  const [explanation, setExplanation] = useState<Explanation | null>(null)
  const [explanationError, setExplanationError] = useState('')
  const readOnly = useReadOnly()
  const { can } = useSession()
  const version = dataset?.version
  const exact = Boolean(filters.product && (!dataset?.store_mapped || filters.store))
  const choice = choices?.models.find(item => modelKey(item) === choiceKey)

  useEffect(() => {
    const controller = new AbortController()
    void request<{ dataset: Dataset | null }>('', controller.signal).then(data => {
      if (!controller.signal.aborted) setDataset(data.dataset)
    }).catch((error: Error) => { if (!controller.signal.aborted) setCatalogError(error.message) })
      .finally(() => { if (!controller.signal.aborted) setReady(true) })
    return () => controller.abort()
  }, [revision])

  useEffect(() => {
    if (!version) return
    const controller = new AbortController()
    void request<Report>('', controller.signal, { version, ...filters, lookback: days })
      .then(data => { if (!controller.signal.aborted) setReport(data) })
      .catch((error: Error) => { if (!controller.signal.aborted) setReportError(error.message) })
    return () => controller.abort()
  }, [version, filters, days, revision])

  useEffect(() => {
    if (!version || !exact) return
    const controller = new AbortController()
    void forecastRequest<Choices>('/models', controller.signal, { version, ...filters }).then(data => {
      if (controller.signal.aborted) return
      setChoices(data)
      const candidate = data.models.find(item => item.selected) ?? data.models.find(item => item.recommended) ?? data.models[0]
      setChoiceKey(candidate ? modelKey(candidate) : '')
    }).catch((error: Error) => { if (!controller.signal.aborted) setModelError(error.message) })
    return () => controller.abort()
  }, [version, exact, filters, revision])

  useEffect(() => {
    if (!version || !choice) return
    const controller = new AbortController()
    void request<Explanation>('/model', controller.signal, { version, ...filters, run_id: choice.run_id, model: choice.model })
      .then(data => { if (!controller.signal.aborted) setExplanation(data) })
      .catch((error: Error) => { if (!controller.signal.aborted) setExplanationError(error.message) })
    return () => controller.abort()
  }, [version, choice, filters, revision])

  function clearEvidence() {
    setReport(null); setReportError(''); setChoices(null); setChoiceKey('')
    setModelError(''); setExplanation(null); setExplanationError('')
  }

  function update(next: Filters) {
    clearEvidence()
    setFilters(next)
  }

  function refresh() {
    clearEvidence()
    setReady(false); setCatalogError('')
    setRevision(value => value + 1)
  }

  return <div className="demand-analytics business-insights">
    <div className="overview-head da-heading"><div><h1>Insights</h1><p>Explore business findings and explain forecasts from the active dataset.</p></div>
      {dataset && <div className="da-version"><Database size={17} aria-hidden /><div><strong>Active dataset · v{dataset.version}</strong>
        <span title={dataset.filename}>{dataset.filename}</span></div><button type="button" className="icon-button" aria-label="Refresh evidence"
          onClick={refresh}><RefreshCw size={15} aria-hidden /></button></div>}
    </div>
    {!ready && <p className="da-status" role="status">Loading the active dataset…</p>}
    {catalogError && <p className="da-status da-error" role="alert">{catalogError} <button type="button" className="da-text-button" onClick={refresh}>Retry</button></p>}
    {ready && !dataset && !catalogError && <section className="panel empty">
      <span className="empty-icon"><Lightbulb size={25} aria-hidden /></span><h2>No active dataset</h2>
      <p>Activate a CSV to generate business findings. Train a model to explain a forecast.</p><Link className="button" to="/data-center">Open Data Center</Link>
    </section>}
    {ready && !dataset && !readOnly && can('procure') && <SupplierManagement version={version} />}
    {dataset && <>
      <section className="panel da-filters" aria-labelledby="ins-selection">
        <div className="da-filter-heading"><h2 id="ins-selection">Evidence scope</h2></div>
        <div className="ins-filters">
          <FacetFilter dimension="category" label="Category" version={dataset.version} filters={filters} enabled={dataset.category_mapped}
            onChange={category => update({ ...filters, category, product: undefined })} />
          <FacetFilter dimension="store" label="Store" version={dataset.version} filters={filters} enabled={dataset.store_mapped}
            onChange={store => update({ ...filters, store, product: undefined })} />
          <FacetFilter dimension="product" label="Product" version={dataset.version} filters={filters} enabled
            onChange={product => update({ ...filters, product })} />
          <label><span>Sales lookback</span><select value={days} onChange={event => {
            setReport(null); setReportError('')
            setDays(periods.find(value => value === Number(event.target.value)) ?? 90)
          }}>
            {periods.map(period => <option key={period} value={period}>{period} calendar days</option>)}</select></label>
        </div>
        <p className="ins-note">Model and inventory findings use the selected series and their own forecast cutoffs. Sales lookback applies to observed sales findings.</p>
      </section>
      <nav className="panel ins-section-nav" aria-label="Insights sections">
        <a href="#ins-executive">Recommendations</a><a href="#ins-abc-xyz">Inventory classification</a>
        <a href="#ins-business">Business findings</a><a href="#ins-model">Model evidence</a>
        {!readOnly && <a href="#ins-supply">Supplier and transfer evidence</a>}
      </nav>
      <InventoryClassification key={dataset.version} version={dataset.version} filters={filters} lookback={days} revision={revision} />
      <section aria-labelledby="ins-business" className="ins-results">
        <h2 id="ins-business">Business insights</h2>
        {reportError && <p className="da-status da-error" role="alert">{reportError}</p>}
        {!report && !reportError && <p className="da-status" role="status">Calculating business findings…</p>}
        {report && <>
          <div className="panel ins-summary"><p>{report.start} to {report.end} · {units(report.summary.records)} valid records · {report.summary.products} products · {report.summary.stores} recorded stores</p>
            <dl className="ins-metrics"><div><dt>Observed units</dt><dd>{units(report.summary.units)}</dd></div>
              <div><dt>Observed days</dt><dd>{report.summary.days}</dd></div><div><dt>Mean units per observed day</dt><dd>{fmt(report.summary.mean)}</dd></div></dl>
          </div>
          {report.findings.length > 0 ? <div className="ins-grid">
            {report.findings.map(finding => <FindingCard key={finding.key} finding={finding} />)}</div>
            : <p className="panel da-status">{report.summary.records ? 'No findings met the evidence thresholds for this scope.' : 'No sales records match the selected scope.'}</p>}
        </>}
      </section>
      {!readOnly && <section className="ins-results" aria-labelledby="ins-supply">
        <h2 id="ins-supply">Supplier and transfer evidence</h2>
        {can('procure') && <SupplierManagement version={version} />}
        {version && can('plan') && <TransferAdvice key={JSON.stringify([version, filters.product])} version={version} product={filters.product} />}
      </section>}
      <section className="panel" aria-labelledby="ins-model">
        <header className="panel-head"><div><h2 id="ins-model">Model explainability</h2><p>Inspect the saved model’s exact next-day prediction and historical reliance.</p></div>
          {choices?.models.length ? <label className="ins-picker"><span className="sr-only">Model to explain</span>
            <select value={choiceKey} onChange={event => { setExplanation(null); setExplanationError(''); setChoiceKey(event.target.value) }}>
              {choices.models.map(item => <option key={modelKey(item)} value={modelKey(item)}>
                {item.name} · {item.artifact_version.slice(0, 8)}</option>)}</select></label> : null}</header>
        {!exact && <p className="da-panel-note">Select a product{dataset.store_mapped ? ' and store' : ''} to open its saved models.</p>}
        {exact && !choices && !modelError && <p className="da-panel-note" role="status">Finding saved models…</p>}
        {modelError && <p className="da-panel-note" role="alert">{modelError}</p>}
        {choices && !choices.models.length && <p className="da-panel-note">No compatible trained artifact is available. <Link className="da-text-button" to="/model-lab">Open Model Lab</Link></p>}
        {choice && !explanation && !explanationError && <p className="da-panel-note" role="status">Calculating model evidence…</p>}
        {explanationError && <p className="da-panel-note" role="alert">{explanationError}</p>}
        {explanation && <p className="da-panel-note">Attributions describe how the saved model used its inputs. Observed sales findings have separate evidence and remain noncausal.</p>}
      </section>
      {explanation && <ModelEvidence data={explanation} />}
    </>}
  </div>
}
