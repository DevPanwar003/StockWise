import { planningLink, usePlanningContext } from '../ui/planningContext'
import { PlanningContextNote } from '../ui/PlanningContextNote'
import { summaryUnits as units } from '../ui/format'
import { useSession } from '../SessionGate'
import { formatTimestamp } from '../ui/format'
import { Fragment, useEffect, useRef, useState, type FormEvent } from 'react'
import { Activity, Database, Download, RefreshCw } from 'lucide-react'
import { Link } from 'react-router-dom'
import { WorkflowNav } from '../ui/Workflow'
import { useReadOnly } from '../capabilities'
import { FacetFilter } from '../demand-analytics/FacetFilter'
import { dayLabel, percent, type Filters } from '../demand-analytics/api'
import { exportCsv, modelKey, request, type Choices, type Dataset, type Forecast, type Point } from './api'
import { ForecastChart } from './ForecastChart'
import { ForecastSignals } from './ForecastSignals'
import '../demand-analytics/demand.css'
import './forecast.css'

const horizons = [7, 14, 30] as const
const displayWindows = [30, 90, 180] as const
const value = (number: number | null) => number === null ? '—' : units(number)

function PointDetails({ point }: { point: Point }) {
  return <div className="fc-drill">
    <div><strong>Demand inputs</strong>
      <ul>{point.lags.map(lag => <li key={lag.lag}><span>Lag {lag.lag}</span><strong>{value(lag.value)}</strong><small>{lag.source}</small></li>)}</ul>
    </div>
    <div><strong>Last known business context</strong>
      <dl><div><dt>Observed on</dt><dd>{point.business_date ?? '—'}</dd></div>
        <div><dt>Unit price</dt><dd>{value(point.price)}</dd></div>
        <div><dt>Discount</dt><dd>{point.discount === null ? '—' : percent(point.discount)}</dd></div>
        <div><dt>Promotion</dt><dd>{point.promotion === null ? '—' : point.promotion ? 'Yes' : 'No'}</dd></div>
      </dl>
    </div>
  </div>
}

function ForecastTable({ report }: { report: Forecast }) {
  const { can } = useSession()
  const [opened, setOpened] = useState<string | null>(null)
  const interval = report.uncertainty.level !== null
  const empiricalLevels = ["80", "95"].filter(level => (report.prediction_intervals?.available_days[level] ?? 0) > 0)
  return <section className="panel" aria-labelledby="fc-table">
    <header className="panel-head"><div><h2 id="fc-table">Daily forecast</h2><p>Inspect each forecast’s inputs and their sources.</p></div>
      <button type="button" className="button fc-export" disabled={!can('export')} onClick={() => exportCsv(report)}><Download size={15} aria-hidden /> Download CSV</button></header>
    <div className="table-scroll da-table fc-table" role="region" aria-label="Daily forecast data" tabIndex={0}>
      <table><thead><tr><th scope="col">Date</th><th scope="col">Lead</th><th scope="col">Predicted units</th>
        {interval && <th scope="col">Approximate 95% interval</th>}
        {empiricalLevels.map(level => <th key={level} scope="col">Empirical {level}%</th>)}<th scope="col">Details</th></tr></thead>
        <tbody>{report.points.map(point => <Fragment key={point.date}>
          <tr><th scope="row">{point.date}</th><td>{point.lead}</td><td className="fc-predicted">{value(point.forecast)}</td>
            {interval && <td>{point.lower === null || point.upper === null ? '—' : `${units(point.lower)} to ${units(point.upper)}`}</td>}
            {empiricalLevels.map(level => <td key={level}>{point.intervals?.[level]
              ? `${units(point.intervals[level].lower)} to ${units(point.intervals[level].upper)}` : '—'}</td>)}
            <td><button type="button" className="da-text-button" aria-expanded={opened === point.date}
              aria-label={`Inspect forecast for ${point.date}`} onClick={() => setOpened(opened === point.date ? null : point.date)}>
              {opened === point.date ? 'Close' : 'Inspect'}</button></td>
          </tr>
          {opened === point.date && <tr><td colSpan={(interval ? 5 : 4) + empiricalLevels.length}><PointDetails point={point} /></td></tr>}
        </Fragment>)}</tbody>
      </table>
    </div>
  </section>
}

function Reliability({ report }: { report: Forecast }) {
  const { uncertainty, performance, model, prediction_intervals: empirical } = report
  return <section className="panel fc-reliability" aria-labelledby="fc-reliability">
    <header className="panel-head"><div><h2 id="fc-reliability">Model performance and uncertainty</h2>
      <p>{model.name} · last trained {formatTimestamp(model.trained_at)}</p></div></header>
    <div className="fc-explanation">
      <h3>What this means for buying</h3>
      {performance.test ? <p>On later sales, the model missed by {units(performance.test.mae)} units per day on average.
        {performance.test.bias !== 0 && ` It predicted ${units(Math.abs(performance.test.bias))} units per day ${performance.test.bias < 0 ? 'too few. This can leave you short.' : 'too many. This can leave excess stock.'}`}
        {performance.test.wape != null && ` Total absolute misses were ${percent(performance.test.wape)} of recorded units.`}</p>
        : <p>There is too little later evidence to judge accuracy.</p>}
      {report.monitoring?.demand?.status === 'detected' && <p>Recent sales have changed. Check promotions, trading changes and stock counts before relying on this forecast.</p>}
      <p>These are one-day checks. Errors can differ when planning several days ahead.</p>
      {!Object.keys(empirical?.cumulative ?? {}).length && <p>A verified range for total demand is unavailable. Compare the forecast with recent sales and check confirmed deliveries. Use an explicitly approved stock buffer if planning must proceed.</p>}
    </div>
    <details><summary>Advanced model evidence and accuracy measures</summary>
    <p className="da-panel-note">MAE is the average size of a miss in units. RMSE gives larger misses more weight. WAPE compares total absolute misses with recorded units. Bias shows whether forecasts generally run high or low. Drift means recent sales differ from earlier sales.</p>
    <div className="fc-version-info">Model version <code title={model.artifact_version}>{model.artifact_version}</code>
      <span>Pipeline {model.pipeline_version} · Dataset v{report.dataset_version}</span></div>
    <div className="table-scroll da-table fc-table" role="region" aria-label="One-day model performance" tabIndex={0}>
      <table><thead><tr><th scope="col">Backtest window</th><th scope="col">Days</th><th scope="col">MAE</th>
        <th scope="col">RMSE</th><th scope="col">WAPE</th><th scope="col">Bias</th></tr></thead>
        <tbody>{(['validation', 'test'] as const).map(key => {
          const item = performance[key]
          const dates = performance.windows[key]
          return <tr key={key}><th scope="row">{key === 'test' ? 'Holdout test' : 'Validation'}
            <small>{dates.start} to {dates.end}</small></th><td>{item?.observations ?? '—'}</td>
            <td>{value(item?.mae ?? null)}</td><td>{value(item?.rmse ?? null)}</td>
            <td>{item?.wape == null ? '—' : percent(item.wape)}</td><td>{value(item?.bias ?? null)}</td></tr>
        })}</tbody>
      </table>
    </div>
    {performance.test_note && <p className="da-panel-note">{performance.test_note}</p>}
    <ForecastSignals signals={report.monitoring ?? {}} />
    {empirical && <div className="fc-explanation">
      <h3>Fixed-origin uncertainty</h3><p>{empirical.reason}</p>
      <p>{empirical.origin_count} calibration windows · 80% on {empirical.available_days["80"]} days · 95% on {empirical.available_days["95"]} days.</p>
      <p>Horizon total · {['80', '95'].map(level => {
        const bounds = empirical.cumulative[level]
        return `${level}% ${bounds ? units(bounds.lower) + ' to ' + units(bounds.upper) : 'unavailable'}`
      }).join(' · ')}. Total bounds use cumulative errors.</p>
    </div>}
    <div className="fc-explanation">
      <h3>{uncertainty.level ? 'Approximate 95% prediction intervals' : 'Legacy approximate intervals unavailable'}</h3>
      <p>{uncertainty.reason ?? `The exponential-smoothing interval uses ${uncertainty.calibration_days} one-day holdout errors. It widens with lead time under an assumption of independent, stable, approximately normal errors. The lower bound is floored at zero. Coverage is nominal and future errors can differ from the holdout.`}</p>
      <ul>{report.warnings.map(item => <li key={item}>{item}</li>)}</ul>
    </div>
    </details>
  </section>
}

function Results({ report, workspace }: { report: Forecast; workspace: string }) {
  const { summary } = report
  const cards = [
    ['Total predicted demand', value(summary.total), `${summary.available_days} of ${report.horizon} forecast dates available`],
    ['Average forecast', value(summary.average), 'Units per day across the horizon'],
    ['Forecast trend', summary.trend ?? '—', summary.change === null ? 'Complete horizon needed' : `${value(summary.change)} units from first to last day`],
    ['Forecast origin', dayLabel(report.cutoff), 'Last observed day for this series'],
  ]
  return <div className="fc-results">
    <WorkflowNav label="Forecast results" sections={[
      ['fc-chart', 'Forecast chart'], ['fc-table', 'Daily values'], ['fc-reliability', 'Model evidence'],
    ]} />
    <div className="kpi-grid fc-kpis">{cards.map(([label, metric, detail]) => <article className="panel kpi" key={label}>
      <div className="kpi-head"><h2>{label}</h2><span className="metric-icon good"><Activity size={17} aria-hidden /></span></div>
      <strong className="kpi-value">{metric}</strong><p className="kpi-note">{detail}</p>
    </article>)}</div>
    <p><Link to={planningLink('/inventory-risk', workspace, { ...report, version: report.dataset_version, origin: report.cutoff })}>
      Check stock risk for this product and store</Link> · Inventory Risk uses the forecast currently available to planning.</p>
    <ForecastChart data={report} />
    <ForecastTable report={report} />
    <Reliability report={report} />
  </div>
}

export default function ForecastStudio() {
  const linked = usePlanningContext()
  const readOnly = useReadOnly()
  const canPlan = useSession().can('plan')
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)
  const [dataset, setDataset] = useState<Dataset | null>(null)
  const [catalogLoading, setCatalogLoading] = useState(true)
  const [catalogError, setCatalogError] = useState('')
  const [revision, setRevision] = useState(0)
  const [filters, setFilters] = useState<Filters>({})
  const [choices, setChoices] = useState<Choices | null>(null)
  const [choicesLoading, setChoicesLoading] = useState(false)
  const [choicesError, setChoicesError] = useState('')
  const [choice, setChoice] = useState('')
  const [horizon, setHorizon] = useState<(typeof horizons)[number]>(7)
  const [history, setHistory] = useState<(typeof displayWindows)[number]>(90)
  const [report, setReport] = useState<Forecast | null>(null)
  const [forecastLoading, setForecastLoading] = useState(false)
  const [forecastError, setForecastError] = useState('')
  const running = useRef<AbortController | null>(null)
  const version = dataset?.version
  const storeMapped = dataset?.store_mapped
  const auto = choice === "__auto__" ? choices?.auto?.[horizon] : undefined
  const selectedModel = auto ? auto.choice : choices?.models.find(item => modelKey(item) === choice)

  function clearForecast() {
    running.current?.abort()
    setReport(null)
    setForecastError('')
    setForecastLoading(false)
    setSaved(false)
  }

  useEffect(() => {
    const controller = new AbortController()
    void request<{ dataset: Dataset | null }>('', controller.signal).then(data => {
      if (!controller.signal.aborted) setDataset(data.dataset)
    }).catch((error: Error) => { if (!controller.signal.aborted) setCatalogError(error.message) })
      .finally(() => { if (!controller.signal.aborted) setCatalogLoading(false) })
    return () => controller.abort()
  }, [revision])

  useEffect(() => {
    if (!version || !filters.product || (storeMapped && !filters.store)) return
    const controller = new AbortController()
    setChoicesLoading(true)
    void request<Choices>('/models', controller.signal, { version, ...filters }).then(data => {
      if (controller.signal.aborted) return
      setChoices(data)
      const next = data.models.find(model => model.selected) ?? data.models.find(model => model.recommended) ?? data.models[0]
      setChoice(next ? modelKey(next) : '')
    }).catch((error: Error) => { if (!controller.signal.aborted) setChoicesError(error.message) })
      .finally(() => { if (!controller.signal.aborted) setChoicesLoading(false) })
    return () => controller.abort()
  }, [version, storeMapped, filters, revision])

  useEffect(() => {
    if (linked.scope && linked.scope.version === version) {
      setFilters({ product: linked.scope.product, store: linked.scope.store ?? undefined })
    }
  }, [linked.scope, version])
  useEffect(() => () => running.current?.abort(), [])

  function selectSeries(next: Filters) {
    clearForecast()
    setChoices(null)
    setChoice('')
    setChoicesError('')
    setChoicesLoading(false)
    setFilters(next)
  }

  function refresh() {
    selectSeries({})
    setCatalogError('')
    setCatalogLoading(true)
    setRevision(value => value + 1)
  }

  async function forecast(event: FormEvent) {
    event.preventDefault()
    if (!version || !selectedModel || forecastLoading) return
    clearForecast()
    const controller = new AbortController()
    running.current = controller
    setForecastLoading(true)
    try {
      const data = await request<Forecast>('', controller.signal, {
        version, ...filters, run_id: selectedModel.run_id, model: selectedModel.model, horizon, history_days: history,
      })
      if (!controller.signal.aborted) setReport(data)
    } catch (error) {
      if (!controller.signal.aborted) setForecastError(error instanceof Error ? error.message : 'The forecast failed.')
    } finally {
      if (!controller.signal.aborted) setForecastLoading(false)
    }
  }

  async function saveForPlanning() {
    if (!report || saving) return
    const controller = new AbortController()
    const shown = report
    setSaving(true)
    setForecastError('')
    try {
      await request('/save', controller.signal, {
        version: shown.dataset_version, product: shown.product, store: shown.store, category: shown.category,
        run_id: shown.model.run_id, model: shown.model.model, horizon: shown.horizon,
      })
      setSaved(true)
    } catch (error) {
      setForecastError(error instanceof Error ? error.message : 'The planning forecast could not be saved.')
    } finally {
      setSaving(false)
    }
  }

  return <div className="demand-analytics forecast-studio">
    <div className="overview-head da-heading"><div><h1>Forecast Studio</h1><p>Generate multi-day demand forecasts from trained models.</p></div>
      {dataset && <div className="da-version"><Database size={17} aria-hidden /><div><strong>Active dataset · v{dataset.version}</strong>
        <span title={dataset.filename}>{dataset.filename}</span></div><button className="icon-button" type="button"
          aria-label="Refresh active dataset" onClick={refresh}><RefreshCw size={15} aria-hidden /></button></div>}
    </div>
    {catalogLoading && <p className="da-status" role="status">Loading the active dataset…</p>}
    {catalogError && <p className="da-status da-error" role="alert">{catalogError} <button type="button" className="da-text-button" onClick={refresh}>Retry</button></p>}
    {!catalogLoading && !catalogError && !dataset && <section className="panel empty">
      <span className="empty-icon"><Activity size={24} aria-hidden /></span><h2>No active dataset</h2>
      <p>Activate a CSV in Data Center and train a model in Model Lab to generate a forecast.</p>
      <Link className="button" to="/data-center">Open Data Center</Link>
    </section>}
    {dataset && <section className="panel da-filters" aria-labelledby="fc-settings">
      <div className="da-filter-heading"><h2 id="fc-settings">Forecast settings</h2></div>
      <form onSubmit={forecast} className="fc-controls"><fieldset disabled={saving} style={{ display: 'contents' }}>
        <FacetFilter dimension="category" label="Category" version={dataset.version} filters={filters}
          enabled={dataset.category_mapped} onChange={category => selectSeries({ ...filters, category, product: undefined })} />
        <FacetFilter dimension="store" label="Store" version={dataset.version} filters={filters}
          enabled={dataset.store_mapped} onChange={store => selectSeries({ ...filters, store, product: undefined })} />
        <FacetFilter dimension="product" label="Product" version={dataset.version} filters={filters}
          enabled onChange={product => selectSeries({ ...filters, product })} />
        <label className="fc-model"><span>Saved model</span><select value={choice} disabled={!choices?.models.length}
          onChange={event => { clearForecast(); setChoice(event.target.value) }}>
          {!choices?.models.length && <option value="">{choicesLoading ? 'Finding trained models…' : choices ? 'No compatible models' : 'Choose a series first'}</option>}
          {choices?.auto && <option value="__auto__">Auto Select for this horizon</option>}
          {choices?.models.map(model => <option value={modelKey(model)} key={modelKey(model)}>
            {model.name} · {model.artifact_version.slice(0, 8)}{model.selected ? ' · Selected in Model Lab' : model.recommended ? ' · Validation leader' : ''}
          </option>)}
        </select></label>
        <label><span>Forecast horizon</span><select value={horizon} onChange={event => {
          clearForecast(); setHorizon(horizons.find(item => item === Number(event.target.value)) ?? 7)
        }}>{horizons.map(item => <option key={item} value={item}>{item} days</option>)}</select></label>
        <label><span>History shown</span><select value={history} onChange={event => {
          clearForecast(); setHistory(displayWindows.find(item => item === Number(event.target.value)) ?? 90)
        }}>{displayWindows.map(item => <option key={item} value={item}>{item} calendar days</option>)}</select></label>
        <button type="submit" className="button fc-run" disabled={!selectedModel || forecastLoading || choicesLoading}>
          <Activity size={16} aria-hidden /> Generate forecast</button>
      </fieldset></form>
      {auto && <p className="fc-scope-note" role="status"><strong>Auto Select · {auto.status.replaceAll("_", " ")}</strong> {auto.reason}
        {auto.choice && ` ${auto.choice.name} · run ${auto.choice.run_id.slice(0, 8)} · artifact ${auto.choice.artifact_version.slice(0, 8)}.`}</p>}
      <p className="fc-scope-note">Category narrows the series selectors. Each saved model uses its full product and store history. The history window controls the chart display.</p>
      {choicesLoading && <p className="da-status" role="status">Finding trained models…</p>}
      {choicesError && <p className="da-status da-error" role="alert">{choicesError}
        <button type="button" className="da-text-button" onClick={() => selectSeries({ ...filters })}> Retry models</button></p>}
      {choices && (choices.models.length ? <p className="fc-scope-note">Forecast origin · {choices.cutoff} · {units(choices.observed_days)} observed days</p>
        : <div className="fc-empty-model" role="status">
          {choices.observed_days < choices.minimum_training_days
            ? `This series has ${choices.observed_days} observed ${choices.observed_days === 1 ? 'day' : 'days'}. Model Lab needs at least ${choices.minimum_training_days} to make chronological splits.`
            : 'No compatible trained model is saved for this series. Train it in Model Lab, then return here.'}
          {choices.observed_days >= choices.minimum_training_days && <Link className="da-text-button" to="/model-lab">Open Model Lab</Link>}
        </div>)}
    </section>}
    {forecastLoading && <p className="da-status" role="status">Generating the forecast from the saved model…</p>}
    {forecastError && <p className="panel da-status da-error" role="alert">{forecastError}</p>}
    {report && !readOnly && canPlan && <div className="panel fc-plan-actions">
      <p><strong>{report.product} / {report.store ?? 'Storeless'}</strong> · {report.horizon}-day forecast · {report.model.name}</p>
      <button className="button" type="button" disabled={saving || saved || !report.summary.available_days}
        onClick={() => void saveForPlanning()}>{saving ? 'Saving…' : 'Save forecast for planning'}</button>
      {saved && <p role="status">Saved for Inventory Risk and Replenishment for this product and store.</p>}
    </div>}
    <PlanningContextNote scope={linked.scope} warning={linked.warning} />
    {report && <Results report={report} workspace={linked.workspace} />}
  </div>
}
