import { useEffect, useState, type FormEvent, type ReactNode } from 'react'
import { Activity, CalendarDays, ChartColumn, Database, Layers3, Lightbulb, Package, RefreshCw, Wallet } from 'lucide-react'
import { Link } from 'react-router-dom'
import { amount, dayLabel, display, loadReport, percent, units, type DemandResponse, type Dimension, type Filters, type Grain, type Report } from './api'
import { DemandPatterns, Panel, Ranking, Trend } from './Charts'
import { FacetFilter } from './FacetFilter'
import { RecordInspector, type Window } from './RecordInspector'
import './demand.css'

function Metric({ label, value, detail, icon }: { label: string; value: string; detail: string; icon: ReactNode }) {
  return <article className="panel kpi">
    <div className="kpi-head"><h2>{label}</h2><span className="metric-icon good">{icon}</span></div>
    <strong className="kpi-value">{value}</strong><p className="kpi-note">{detail}</p>
  </article>
}

function Outliers({ report, inspect }: { report: Report; inspect: (next: Window) => void }) {
  const outliers = report.outliers
  return <Panel id="da-outliers" title="Unusual daily totals" subtitle="Potential outliers identified with 1.5× interquartile-range fences.">
    {outliers.lower === null || outliers.upper === null ? <p className="da-panel-note">At least eight observed days are needed to assess outliers.</p> : <>
      <p className="da-panel-note">{units(outliers.count)} flagged days. Fences run from {units(outliers.lower)} to {units(outliers.upper)} units.</p>
      {outliers.examples.length > 0 && <div className="table-scroll da-table" role="region" aria-label="Outlier data" tabIndex={0}>
        {outliers.count > outliers.examples.length && <p>Showing the {outliers.examples.length} farthest from a fence.</p>}
        <table><thead><tr><th scope="col">Date</th><th scope="col">Units</th><th scope="col">Direction</th><th scope="col">Source</th></tr></thead>
          <tbody>{outliers.examples.map(item => <tr key={item.date}><th scope="row">{item.date}</th><td>{units(item.units)}</td>
            <td>{item.direction}</td><td><button className="da-text-button" type="button" onClick={() => inspect({ start: item.date, end: item.date })}
              aria-label={`Inspect outlier records from ${item.date}`}>Inspect records</button></td></tr>)}</tbody>
        </table>
      </div>}
    </>}
  </Panel>
}

function Variability({ report }: { report: Report }) {
  return <Panel id="da-variability" title="Demand variability" subtitle="Calculated from observed daily unit totals.">
    <dl className="da-variability">
      <div><dt>Mean daily units</dt><dd>{display(report.summary.mean)}</dd></div>
      <div><dt>Population standard deviation</dt><dd>{display(report.summary.deviation)}</dd></div>
      <div><dt>Coefficient of variation</dt><dd>{display(report.summary.cv, percent)}</dd></div>
    </dl>
    <p className="da-panel-note">Standard deviation requires two observed days. The coefficient is standard deviation divided by the mean and is unavailable when the mean is zero.</p>
  </Panel>
}

function Insights({ report }: { report: Report }) {
  return <Panel id="da-insights" title="What stands out" subtitle="Computed for the current selection.">
    <ul className="da-insights">{report.insights.map(insight => <li key={insight.title}>
      <Lightbulb size={16} aria-hidden /><div><strong>{insight.title}</strong><p>{insight.detail}</p></div>
    </li>)}</ul>
  </Panel>
}

export default function DemandAnalytics() {
  const [data, setData] = useState<DemandResponse | null>(null)
  const [filters, setFilters] = useState<Filters>({})
  const [draft, setDraft] = useState<Pick<Filters, 'start' | 'end'>>({})
  const [grain, setGrain] = useState<Grain>('day')
  const [older, setOlder] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [dateError, setDateError] = useState('')
  const [reload, setReload] = useState(0)
  const [inspection, setInspection] = useState<Window | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    void loadReport(filters, grain, older, controller.signal)
      .then(result => { if (!controller.signal.aborted) setData(result) })
      .catch((failure: Error) => { if (!controller.signal.aborted) setError(failure.message) })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [filters, grain, older, reload])

  function startLoading() {
    setError('')
    setLoading(true)
  }

  function refresh() {
    startLoading()
    setInspection(null)
    setReload(value => value + 1)
  }

  function updateFilters(next: Filters) {
    startLoading()
    setFilters(next)
    setOlder(0)
    setInspection(null)
  }

  function resetFilters() {
    setDraft({})
    setDateError('')
    updateFilters({})
  }

  function applyDates(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const start = draft.start || undefined
    const end = draft.end || undefined
    const first = start || dataset?.date_min
    const last = end || dataset?.date_max
    if (first && last && first > last) {
      setDateError('Choose a start date on or before the end date.')
      return
    }
    setDateError('')
    updateFilters({ ...filters, start, end })
  }

  function changeDimension(dimension: Dimension, value?: string) {
    updateFilters({ ...filters, [dimension]: value, ...(dimension === 'category' ? { product: undefined } : {}) })
  }

  function inspect(next: Window) {
    if (!loading) setInspection(next)
  }

  const dataset = data?.dataset
  const report = data?.report
  const summary = report?.summary
  const hasRows = Boolean(summary?.records)
  return <div className="demand-analytics">
    <div className="overview-head da-heading">
      <div><h1>Demand Analytics</h1><p>Explore sales volume, product performance, and demand patterns.</p></div>
      {dataset && <div className="da-version"><Database size={17} aria-hidden />
        <div><strong>Active dataset · v{dataset.version}</strong><span title={dataset.filename}>{dataset.filename}</span></div>
        <button className="icon-button" type="button" aria-label="Refresh active dataset" disabled={loading} onClick={refresh}><RefreshCw size={15} aria-hidden /></button>
      </div>}
    </div>

    {dataset && <section className="panel da-filters" aria-labelledby="da-filters-heading">
      <div className="da-filter-heading"><h2 id="da-filters-heading">Filters</h2>
        <button className="da-text-button" type="button" onClick={resetFilters}>Reset filters</button>
      </div>
      <div className="da-filter-grid">
        <form className="da-date-form" onSubmit={applyDates}>
          <label><span>Start date</span><input type="date" value={draft.start ?? dataset.date_min}
            onChange={event => setDraft({ ...draft, start: event.target.value })} /></label>
          <label><span>End date</span><input type="date" value={draft.end ?? dataset.date_max}
            onChange={event => setDraft({ ...draft, end: event.target.value })} /></label>
          <button className="button" type="submit"><CalendarDays size={15} aria-hidden />Apply dates</button>
        </form>
        <FacetFilter key={`store-${dataset.version}`} dimension="store" label="Store" version={dataset.version}
          filters={filters} enabled={dataset.store_mapped} onChange={value => changeDimension('store', value)} />
        <FacetFilter key={`category-${dataset.version}`} dimension="category" label="Category" version={dataset.version}
          filters={filters} enabled={dataset.category_mapped} onChange={value => changeDimension('category', value)} />
        <FacetFilter key={`product-${dataset.version}`} dimension="product" label="Product" version={dataset.version}
          filters={filters} enabled onChange={value => changeDimension('product', value)} />
      </div>
      {dateError && <p className="da-status da-error" role="alert">{dateError}</p>}
    </section>}

    {loading && <div className="da-status" role="status">{data ? 'Updating analytics…' : 'Loading analytics…'}</div>}
    {error && <div className="panel da-status da-error" role="alert">
      {error} <button className="da-text-button" type="button" onClick={refresh}><RefreshCw size={14} /> Retry</button>
    </div>}
    {!loading && !error && data && !dataset && <section className="panel empty">
      <span className="empty-icon"><ChartColumn size={24} aria-hidden /></span><h2>No active dataset</h2>
      <p>Upload, validate, and activate a retail CSV in Data Center to explore its sales.</p>
      <Link className="button" to="/data-center">Open Data Center</Link>
    </section>}

    {!error && dataset && report && summary && (!hasRows ? <section className="panel empty">
      <span className="empty-icon"><ChartColumn size={24} aria-hidden /></span><h2>No sales records match</h2>
      <p>Change your dates or filters to explore another selection.</p>
      <button className="button" type="button" onClick={resetFilters}>Clear selection</button>
    </section> : <div className="da-results" aria-busy={loading}>
      <div className="da-context">
        <p><strong>{dayLabel(report.start)} – {dayLabel(report.end)}</strong> · {units(summary.records)} valid records
          {dataset.excluded > 0 && <span> · {units(dataset.excluded)} invalid required-field records excluded across this version</span>}</p>
        <button type="button" className="da-text-button" disabled={loading} onClick={() => inspect({})}>View source records</button>
      </div>
      <div className="kpi-grid da-kpis">
        <Metric label="Units sold" value={units(summary.units)} detail="Across matching records" icon={<Package size={17} aria-hidden />} />
        <Metric label="Recorded revenue" value={display(summary.revenue, amount)}
          detail={dataset.price_mapped ? `${units(summary.priced_records)} of ${units(summary.records)} records priced · source currency` : 'Unit price is unmapped'}
          icon={<Wallet size={17} aria-hidden />} />
        <Metric label="Products" value={units(summary.distinct_products)} detail="Distinct observed product IDs" icon={<Layers3 size={17} aria-hidden />} />
        <Metric label="Observed days" value={units(summary.observed_days)} detail={`${units(summary.missing_days)} selected days without records`}
          icon={<Activity size={17} aria-hidden />} />
      </div>
      {inspection && <RecordInspector key={JSON.stringify(inspection)} dataset={dataset} filters={filters}
        window={inspection} onClose={() => setInspection(null)} />}
      <div className="da-primary-grid">
        <Trend report={report} grain={grain} priceMapped={dataset.price_mapped}
          setGrain={value => { startLoading(); setGrain(value); setOlder(0) }}
          setOlder={value => { startLoading(); setOlder(value) }}
          inspect={point => inspect({ start: point.start, end: point.end })} />
        <Insights report={report} />
      </div>
      <div className="da-grid">
        <Ranking id="da-top" title="Top-performing products" subtitle="Highest observed units sold, up to eight products."
          groups={report.top_products} priceMapped={dataset.price_mapped} onDrill={value => changeDimension('product', value)} />
        <Ranking id="da-low" title="Lowest-volume products" subtitle="Lowest observed units sold, up to eight products. Use this as a review list."
          groups={report.low_products} priceMapped={dataset.price_mapped} onDrill={value => changeDimension('product', value)} />
        {dataset.store_mapped ? <Ranking id="da-stores" title="Store comparison" subtitle="Up to eight stores by observed units. Select a store to drill down."
          groups={report.stores} priceMapped={dataset.price_mapped} compare onDrill={value => changeDimension('store', value)} />
          : <Panel id="da-stores" title="Store comparison"><p className="da-panel-note">Store ID is unmapped in the active version.</p></Panel>}
        {dataset.category_mapped ? <Ranking id="da-categories" title="Category comparison" subtitle="Up to eight categories by observed units. Select a category to explore its products."
          groups={report.categories} priceMapped={dataset.price_mapped} compare onDrill={value => changeDimension('category', value)} />
          : <Panel id="da-categories" title="Category comparison"><p className="da-panel-note">Category is unmapped in the active version.</p></Panel>}
        <Variability report={report} />
        <DemandPatterns report={report} />
        <Outliers report={report} inspect={inspect} />
      </div>
      <p className="da-method">Includes valid duplicate records and flagged outliers as recorded. Revenue sums units × unit price for priced records.</p>
    </div>)}
  </div>
}



