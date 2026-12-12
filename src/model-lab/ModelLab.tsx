import { formatTimestamp } from '../ui/format'
import { useEffect, useState, type FormEvent } from 'react'
import { Activity, Database, FlaskConical, Play, RefreshCw } from 'lucide-react'
import { Link } from 'react-router-dom'
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { compact, percent, units, type Filters } from '../demand-analytics/api'
import { FacetFilter } from '../demand-analytics/FacetFilter'
import { useSession } from '../SessionGate'
import { useReadOnly } from '../capabilities'
import { ForecastSignals } from '../forecast-studio/ForecastSignals'
import { get, runPath, type Catalog, type Forecast, type Model, type Result, type RollingBacktest, type Run, type RunSummary } from './api'
import '../demand-analytics/demand.css'
import './model-lab.css'

const fmt = (value: number | null | undefined) => value == null ? '—' : units(value)
const duration = (value: number | null) => value === null ? '—' : value < .001 ? '<1 ms' : `${(value * 1000).toFixed(0)} ms`

function Leaderboard({ result, selected, busy, onSelect }: {
  result: Result; selected: string | null; busy: boolean; onSelect: (model: string) => void
}) {
  const [metricWindow, setMetricWindow] = useState<'validation' | 'test'>('validation')
  const timing = result.windows?.[metricWindow]
  const ranked = [...result.models].sort((a, b) =>
    (a.validation?.mae ?? Infinity) - (b.validation?.mae ?? Infinity)
      || (a.validation?.rmse ?? Infinity) - (b.validation?.rmse ?? Infinity))
  return <section className="panel" aria-labelledby="ml-leaderboard">
    <header className="panel-head"><div><h2 id="ml-leaderboard">{result.backtest ? 'One-day diagnostics' : 'Model leaderboard'}</h2>
      <p>{timing ? `${timing.start} to ${timing.end} · ${units(timing.observations)} shared observed dates` : 'More observed days are needed to create chronological splits.'}</p></div>
      <div className="ml-switch" role="group" aria-label="Metrics window">
        <button type="button" aria-pressed={metricWindow === 'validation'} onClick={() => setMetricWindow('validation')}>Validation</button>
        <button type="button" aria-pressed={metricWindow === 'test'} onClick={() => setMetricWindow('test')}>Holdout test</button>
      </div>
    </header>
    <div className="table-scroll da-table ml-table" role="region" aria-label="Model metrics" tabIndex={0}>
      <table><thead><tr><th scope="col">Model</th><th scope="col">Status</th><th scope="col">MAE</th><th scope="col">RMSE</th>
        <th scope="col">WAPE</th><th scope="col">Bias</th><th scope="col">Observations</th><th scope="col">Fit time</th><th scope="col">Action</th></tr></thead>
        <tbody>{ranked.map(model => {
          const m = model[metricWindow]
          return <tr key={model.model} className={selected === model.model ? 'ml-selected-row' : undefined}>
            <th scope="row"><strong>{model.name}</strong>
              {!result.backtest && result.recommended === model.model && <span className="ml-leader">Validation leader</span>}
              {selected === model.model && <span className="ml-selected">Selected</span>}
            </th>
            <td><strong>{model.status === 'trained' ? (model.artifact_version ? 'Trained' : 'Validation complete') : model.status === 'failed' ? 'Failed' : 'Ineligible'}</strong>
              {model.reason && <p>{model.reason}</p>}
              {metricWindow === 'test' && model.test_note && <p>{model.test_note}</p>}</td>
            <td>{fmt(m?.mae)}</td><td>{fmt(m?.rmse)}</td><td>{m?.wape == null ? '—' : percent(m.wape)}</td>
            <td>{fmt(m?.bias)}</td><td>{fmt(m?.observations)}</td><td>{duration(model.training_seconds)}</td>
            <td>{model.artifact_version && <button type="button" className="button ml-select" disabled={busy || selected === model.model}
              onClick={() => onSelect(model.model)} aria-label={`Select ${model.name}`}>Select</button>}</td>
          </tr>
        })}</tbody>
      </table>
    </div>
    <p className="da-panel-note">These diagnostics update observed history between one-day predictions. For 7-, 14-, or 30-day accuracy, use the fixed-origin rolling backtest.{result.backtest ? ' This run uses rolling validation for its recommendation.' : ' This run recommends using one-day validation MAE, then RMSE.'}</p>
    <p className="da-panel-note">Bias is forecast minus actual, averaged in units. WAPE is unavailable for zero total actual demand or an unrepresentable ratio. Fit time includes the validation, test, and deployment fits attempted.</p>
  </section>
}

function Backtest({ models, selected, recommended }: { models: Model[]; selected: string | null; recommended: string | null }) {
  const options = models.filter(model => model.validation != null)
  const [choice, setChoice] = useState<string | null>(null)
  const [interval, setInterval] = useState<'validation' | 'test'>('validation')
  const active = options.find(model => model.model === (choice ?? selected ?? recommended)) ?? options[0]
  const points = active ? active[interval === 'test' ? 'test_points' : 'validation_points'] : []
  if (!active) return null
  return <section className="panel" aria-labelledby="ml-backtest">
    <header className="panel-head"><div><h2 id="ml-backtest">Compare predictions with actuals</h2><p>One-day-ahead forecasts at successive observed dates.</p></div>
      <div className="ml-backtest-controls">
        <label><span className="sr-only">Backtest model</span><select value={active.model} onChange={event => setChoice(event.target.value)}>
          {options.map(option => <option value={option.model} key={option.model}>{option.name}</option>)}</select></label>
        <label><span className="sr-only">Backtest window</span><select value={interval}
          onChange={event => setInterval(event.target.value === 'test' ? 'test' : 'validation')}>
          <option value="validation">Validation</option><option value="test">Holdout test</option></select></label>
      </div>
    </header>
    {points.length > 0 ? <>
      <div className="ml-legend"><span>Actual units</span><span>Forecast units</span></div>
      <div className="da-chart" aria-label="Actual and predicted units">
        <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 400, height: 245 }}>
          <LineChart data={points} accessibilityLayer margin={{ top: 10, right: 18, bottom: 0, left: 0 }}>
            <CartesianGrid vertical={false} stroke="var(--border)" strokeDasharray="4 5" />
            <XAxis dataKey="date" stroke="var(--muted)" minTickGap={24} tick={{ fontSize: 11 }} tickFormatter={value => String(value).slice(5)} />
            <YAxis width={46} stroke="var(--muted)" tickFormatter={compact} tick={{ fontSize: 11 }} />
            <Tooltip contentStyle={{ background: 'var(--surface)', border: '1px solid var(--border)' }} formatter={value => units(Number(value))} />
            <Line name="Actual" dataKey="actual" stroke="var(--chart-prior)" strokeWidth={2} dot={false} isAnimationActive={false} />
            <Line name="Forecast" dataKey="forecast" stroke="var(--accent)" strokeWidth={2} dot={false} connectNulls={false} isAnimationActive={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>
      <details className="da-table-details"><summary>Inspect backtest observations</summary>
        <div className="table-scroll da-table" role="region" aria-label="Backtest observations" tabIndex={0}>
          <table><thead><tr><th scope="col">Date</th><th scope="col">Actual units</th><th scope="col">Forecast units</th></tr></thead>
            <tbody>{points.map(point => <tr key={point.date}><th scope="row">{point.date}</th><td>{fmt(point.actual)}</td><td>{fmt(point.forecast)}</td></tr>)}</tbody>
          </table>
        </div>
      </details>
    </> : <p className="da-panel-note">This model did not produce results for this window.</p>}
  </section>
}

function RollingResults({ report, available, busy, onSelect }: { report: RollingBacktest; available: string[]; busy: boolean; onSelect: (model: string) => void }) {
  const [phase, setPhase] = useState<'validation' | 'test'>('validation')
  const windows = report.windows[phase]
  const auto = report.auto
  return <section className="panel" aria-labelledby="ml-rolling">
    <header className="panel-head"><div><h2 id="ml-rolling">{report.horizon}-day rolling backtest</h2>
      <p>{windows.length ? windows.map(window => `${window.start} to ${window.end}`).join(' · ') : 'No complete shared windows in this period.'}</p></div>
      <div className="ml-switch" role="group" aria-label="Rolling backtest period">
        <button type="button" aria-pressed={phase === 'validation'} onClick={() => setPhase('validation')}>Model selection</button>
        <button type="button" aria-pressed={phase === 'test'} onClick={() => setPhase('test')}>Final holdout</button>
      </div>
    </header>
    {auto && <div className="da-panel-note">
      <strong>Auto Select · {auto.status.replaceAll('_', ' ')}{auto.model && ` · ${report.models.find(row => row.model === auto.model)?.name ?? auto.model}`}</strong>
      <p>{auto.reason} {auto.windows} validation windows.</p>
      {auto.profile && <p>{auto.profile.pattern.replaceAll('_', ' ')} · {auto.profile.history_days} training days · {percent(auto.profile.zero_frequency)} zero demand · ADI {fmt(auto.profile.adi)} · CV² {fmt(auto.profile.cv2)} · weekly trend {auto.profile.weekly_trend == null ? '—' : percent(auto.profile.weekly_trend)} · seasonal correlation {fmt(auto.profile.seasonality_lag7)}</p>}
      {auto.model && available.includes(auto.model) && <button type="button" className="button ml-select" disabled={busy}
        onClick={() => onSelect(auto.model!)}>Apply Auto Select</button>}
      {auto.model && !available.includes(auto.model) && <p>The recommended model has no saved artifact for this run.</p>}
    </div>}
    <div className="table-scroll da-table ml-table" role="region" aria-label="Rolling backtest metrics" tabIndex={0}>
      <table><thead><tr>{['Model', 'Evidence', 'MAE', 'RMSE', 'WAPE', 'MASE', 'Signed bias', 'Days'].map(name =>
        <th key={name} scope="col">{name}</th>)}</tr></thead>
        <tbody>{report.models.map(model => {
          const score = model[phase]
          return <tr key={model.model} className={report.recommended === model.model ? 'ml-selected-row' : undefined}><th scope="row">{model.name}
            {report.recommended === model.model && <span className="ml-leader">Selection leader</span>}</th>
            <td>{score ? 'Complete' : model[phase === 'test' ? 'test_note' : 'validation_note']}</td>
            <td>{fmt(score?.mae)}</td><td>{fmt(score?.rmse)}</td><td>{score?.wape == null ? '—' : percent(score.wape)}</td>
            <td>{fmt(score?.mase)}</td><td>{fmt(score?.bias)}</td><td>{fmt(score?.observations)}</td>
          </tr>
        })}</tbody>
      </table>
    </div>
    <p className="da-panel-note">Selection uses complete shared validation windows, ranked by MAE then RMSE, with both baselines required. Final holdout scores do not change the recommendation.</p>
    <p className="da-panel-note">Bias is forecast minus actual. WAPE requires positive total demand. MASE uses training-only one-day naive errors and is unavailable when a scale is zero or missing.</p>
  </section>
}

function Configuration({ result }: { result: Result }) {
  return <section className="panel" aria-labelledby="ml-configuration">
    <header className="panel-head"><div><h2 id="ml-configuration">Run configuration</h2><p>{units(result.observations)} observed days passed to the chronological splitter.</p></div></header>
    {result.windows && <div className="ml-windows">{(['train', 'validation', 'test'] as const).map(key => {
      const item = result.windows![key]
      return <div key={key}><strong>{key === 'test' ? 'Holdout test' : key === 'train' ? 'Training' : 'Validation'}</strong><span>{item.start} to {item.end}</span><small>{units(item.observations)} dates</small></div>
    })}</div>}
    <details className="da-table-details"><summary>Feature, dependency, and model settings</summary>
      <div className="ml-metadata">
        <p>Pipeline {result.configuration.pipeline_version} · Seed {result.configuration.seed} · NumPy {result.configuration.numpy} ·
          scikit-learn {result.configuration.scikit_learn} · SciPy {result.configuration.scipy} · XGBoost {result.configuration.xgboost ?? 'unavailable'}</p>
        <p>Maximum history {result.configuration.history_limit} observed days. Features use strict previous-day cutoffs. Missing inputs are imputed using the fit window only with missingness indicators.</p>
        <p>{result.configuration.holiday_calendar ? `Known-in-advance holiday calendar · ${result.configuration.holiday_calendar.start} to ${result.configuration.holiday_calendar.end}` : 'Holiday calendar unavailable.'}</p>
        <p>{result.configuration.features.join(', ')}</p>
        <dl>{result.models.map(item => <div key={item.model}><dt>{item.name}</dt><dd><code>{JSON.stringify(item.config)}</code></dd>
          {item.artifact_version && <dd title={item.artifact_version}>Artifact SHA-256 · <code>{item.artifact_version}</code></dd>}</div>)}</dl>
      </div>
    </details>
  </section>
}

export default function ModelLab() {
  const readOnly = useReadOnly()
  const canTrain = useSession().can('train')
  const [catalog, setCatalog] = useState<Catalog | null>(null)
  const [catalogRevision, setCatalogRevision] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [filters, setFilters] = useState<Filters>({})
  const [seed, setSeed] = useState('42')
  const [horizon, setHorizon] = useState('')
  const [run, setRun] = useState<Run | null>(null)
  const [opened, setOpened] = useState<string | null>(null)
  const [pollRevision, setPollRevision] = useState(0)
  const [runError, setRunError] = useState('')
  const [starting, setStarting] = useState(false)
  const [choosing, setChoosing] = useState(false)
  const [forecast, setForecast] = useState<Forecast | null>(null)
  const [forecastError, setForecastError] = useState('')
  const [forecastLoading, setForecastLoading] = useState(false)
  const dataset = catalog?.dataset

  useEffect(() => {
    const controller = new AbortController()
    void get<Catalog>('/runs', controller.signal).then(value => {
      if (!controller.signal.aborted) setCatalog(value)
    }).catch((failure: Error) => { if (!controller.signal.aborted) setError(failure.message) })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [catalogRevision])

  useEffect(() => {
    if (!opened) return
    const controller = new AbortController()
    let timer: number | undefined
    async function poll() {
      try {
        const response = await get<Run>(runPath(opened!), controller.signal)
        if (controller.signal.aborted) return
        setRun(response)
        setRunError('')
        if (response.status === 'running') timer = window.setTimeout(poll, 900)
        else setCatalogRevision(value => value + 1)
      } catch (failure) {
        if (!controller.signal.aborted) setRunError(failure instanceof Error ? failure.message : 'Could not read the model run.')
      }
    }
    void poll()
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [opened, pollRevision])

  useEffect(() => {
    const pending = catalog?.runs.find(item => item.status === 'running')
    if (!opened && pending) {
      setRun({ ...pending, result: null })
      setOpened(pending.id)
    }
  }, [catalog, opened])

  const selected = run?.selected_model
  const runId = run?.id
  useEffect(() => {
    if (!runId || !selected) return
    const controller = new AbortController()
    setForecastLoading(true)
    setForecastError('')
    setForecast(null)
    void get<Forecast>(`${runPath(runId)}/forecast`, controller.signal)
      .then(result => { if (!controller.signal.aborted) setForecast(result) })
      .catch((failure: Error) => { if (!controller.signal.aborted) setForecastError(failure.message) })
      .finally(() => { if (!controller.signal.aborted) setForecastLoading(false) })
    return () => controller.abort()
  }, [runId, selected])

  function open(id: string, summary?: RunSummary) {
    setRun(summary ? { ...summary, result: null } : null)
    setRunError('')
    setForecast(null)
    setForecastError('')
    setForecastLoading(false)
    setOpened(id)
    setPollRevision(value => value + 1)
  }

  async function start(event: FormEvent) {
    event.preventDefault()
    if (!dataset || !filters.product || (dataset.store_mapped && !filters.store)) {
      setRunError('Select a product and its store when mapped.')
      return
    }
    setStarting(true)
    setRunError('')
    try {
      const value = await get<RunSummary>('/runs', undefined, {
        version: dataset.version, product: filters.product, store: filters.store, seed: Number(seed), backtest_horizon: horizon ? Number(horizon) : null,
      })
      open(value.id, value)
      setCatalogRevision(revision => revision + 1)
    } catch (failure) {
      setRunError(failure instanceof Error ? failure.message : 'Training could not start.')
    } finally { setStarting(false) }
  }

  async function pick(model: string) {
    if (!run || choosing) return
    setChoosing(true)
    setRunError('')
    try {
      const selectedRun = await get<RunSummary>(`${runPath(run.id)}/selection`, undefined, { model })
      setRun(previous => previous?.id === selectedRun.id ? { ...previous, ...selectedRun } : previous)
      setCatalogRevision(revision => revision + 1)
    } catch (failure) {
      setRunError(failure instanceof Error ? failure.message : 'The model could not be selected.')
    } finally { setChoosing(false) }
  }

  function refresh() {
    setError('')
    setLoading(true)
    setCatalogRevision(value => value + 1)
  }

  const activeRun = run?.dataset_version === dataset?.version ? run : null
  const isTraining = starting || activeRun?.status === 'running' || catalog?.runs.some(item => item.status === 'running')
  return <div className="demand-analytics model-lab">
    <div className="overview-head da-heading"><div><h1>Model Lab</h1><p>Train and compare one-day-ahead demand forecasts on the active dataset.</p></div>
      {dataset && <div className="da-version"><Database size={17} aria-hidden /><div><strong>Active dataset · v{dataset.version}</strong>
        <span title={dataset.filename}>{dataset.filename}</span></div><button type="button" className="icon-button" aria-label="Refresh runs" onClick={refresh}><RefreshCw size={15} aria-hidden /></button></div>}
    </div>
    {loading && <p className="da-status" role="status">Loading model runs…</p>}
    {error && <p className="da-status da-error" role="alert">{error} <button className="da-text-button" type="button" onClick={refresh}>Retry</button></p>}
    {!loading && !error && catalog && !dataset && <section className="panel empty"><span className="empty-icon"><FlaskConical size={24} aria-hidden /></span>
      <h2>No active dataset</h2><p>Validate and activate a retail CSV in Data Center before training a model.</p><Link className="button" to="/data-center">Open Data Center</Link></section>}
    {dataset && <>
      {!readOnly && canTrain && <section className="panel da-filters" aria-labelledby="ml-settings">
        <div className="da-filter-heading"><h2 id="ml-settings">New training run</h2></div>
        <form className="ml-form" onSubmit={start}>
          <FacetFilter key={`store-${dataset.version}`} dimension="store" label="Store" version={dataset.version} filters={filters}
            enabled={dataset.store_mapped} onChange={store => setFilters({ store })} />
          <FacetFilter key={`product-${dataset.version}`} dimension="product" label="Product" version={dataset.version} filters={filters}
            enabled onChange={product => setFilters({ ...filters, product })} />
          <label><span>Random seed</span><input type="number" required min={0} max={2147483647} value={seed} onChange={event => setSeed(event.target.value)} /></label>
          <label><span>Evaluation horizon</span><select value={horizon} onChange={event => setHorizon(event.target.value)}>
            <option value="">One-day diagnostics</option>{[7, 14, 30].map(days => <option key={days} value={days}>{days} days</option>)}
          </select></label>
          <button type="submit" className="button ml-train" disabled={Boolean(isTraining)}><Play size={15} aria-hidden /> Train models</button>
        </form>
        <p className="ml-method">Chronological split · approximately 60% training, 20% validation, 20% holdout. Rolling backtests use up to five selection windows at 7 days, three at 14 or 30 days, and two final holdout windows. Each forecast starts from the history available at its origin.</p>
      </section>}
      {runError && <p className="da-status da-error" role="alert">{runError}
        {opened && <button type="button" className="da-text-button" onClick={() => setPollRevision(value => value + 1)}> Reload run</button>}</p>}
      {catalog?.runs.length ? <section className="panel ml-history" aria-labelledby="ml-history">
        <header className="panel-head"><div><h2 id="ml-history">Recent runs</h2><p>Saved runs for the active version.</p></div></header>
        <div className="table-scroll da-table ml-table" role="region" aria-label="Run history" tabIndex={0}>
          <table><thead><tr><th scope="col">Product</th><th scope="col">Store</th><th scope="col">Started</th><th scope="col">Status</th><th scope="col">Action</th></tr></thead>
            <tbody>{catalog.runs.map(item => <tr key={item.id}><th scope="row">{item.product}</th><td>{item.store ?? '—'}</td>
              <td>{formatTimestamp(item.started_at)}</td><td>{item.status}</td>
              <td><button className="da-text-button" type="button" disabled={choosing || starting} aria-pressed={opened === item.id} onClick={() => open(item.id, item)}>Open run</button></td></tr>)}</tbody></table>
        </div>
      </section> : null}
      {opened && !activeRun && !runError && <p className="da-status" role="status">Loading run…</p>}
      {activeRun && <div className="ml-results">
        <div className="ml-run-heading"><Activity size={18} aria-hidden /><h2>Run for {activeRun.product}{activeRun.store && ` · ${activeRun.store}`}</h2><span title={activeRun.id}>{activeRun.id.slice(0, 8)}</span></div>
        {activeRun.status === 'running' && <p className="panel da-status" role="status">Training and evaluating eligible models…</p>}
        {activeRun.status === 'failed' && <p className="panel da-status da-error" role="alert">{activeRun.error}</p>}
        {activeRun.result && <>
          {activeRun.selected_model && <section className="panel ml-forecast-hero" aria-labelledby="ml-forecast">
            <header className="panel-head"><div><h2 id="ml-forecast">Selected model forecast</h2>
              <p>{activeRun.result.models.find(item => item.model === activeRun.selected_model)?.name} · next calendar day after the latest observation</p></div></header>
            {forecastLoading && <p className="da-panel-note" role="status">Verifying and loading the saved model…</p>}
            {forecastError && <p className="da-panel-note" role="alert">{forecastError}</p>}
            {forecast && <p className="ml-forecast-value"><strong>{fmt(forecast.forecast)}</strong> {forecast.forecast === null ? 'Required history unavailable' : 'units'} · {forecast.date}</p>}
            {forecast && <p className="da-panel-note">Saved artifact {forecast.artifact_version.slice(0, 8)}. Historical predictions below use their recorded evaluation windows.</p>}
          </section>}
          <Backtest key={`observations-${activeRun.id}`} models={activeRun.result.models} selected={activeRun.selected_model} recommended={activeRun.result.recommended} />
          {activeRun.result.backtest && <RollingResults key={`rolling-${activeRun.id}`} report={activeRun.result.backtest}
            available={activeRun.result.models.filter(model => model.artifact_version).map(model => model.model)}
            busy={choosing || readOnly || !canTrain} onSelect={model => void pick(model)} />}
          <Leaderboard key={`leaderboard-${activeRun.id}`} result={activeRun.result} selected={activeRun.selected_model} busy={choosing || readOnly || !canTrain} onSelect={model => void pick(model)} />
          <details className="panel da-table-details ml-technical"><summary>Run configuration and interval evidence</summary>
            <Configuration result={activeRun.result} />
            {activeRun.result.backtest && <details className="da-panel-note"><summary>Prediction interval availability by model</summary>
              <ul>{activeRun.result.models.map(model => <li key={model.model}>{model.name} · {model.interval_evidence
                ? ['80', '95'].map(level => `${level}% on ${model.interval_evidence!.daily[level].filter(value => value !== null).length} of ${model.interval_evidence!.horizon} days`).join(' · ')
                : 'Insufficient evidence or unsupported model'}</li>)}</ul>
            </details>}
          </details>
          <section className="panel" aria-label="Forecast evidence warnings">
            <ForecastSignals signals={{ ...activeRun.result.monitoring,
              ...activeRun.result.models.find(model => model.model === (activeRun.selected_model ?? activeRun.result?.recommended))?.monitoring }} />
          </section>
        </>}
      </div>}
    </>}
  </div>
}
