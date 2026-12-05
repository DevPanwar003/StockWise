import { useEffect, useState, type FormEvent } from 'react'
import { FlaskConical, Database, RefreshCw } from 'lucide-react'
import { Link } from 'react-router-dom'
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis, YAxis } from 'recharts'
import { compact, monthLabel, percent, units, type Dimension, type Filters } from '../demand-analytics/api'
import { FacetFilter } from '../demand-analytics/FacetFilter'
import '../demand-analytics/demand.css'
import './lab.css'

interface Section {
  key: string; title: string; question: string; data: string; method: string; assumptions: string
  result: string; interpretation: string; limitations: string
  metrics: { label: string; value: number | null }[]
  hypotheses?: string[]
  inference?: {
    test: string | null; statistic: number | null; p: number | null; interval: [number, number] | null
    interval_label: string | null; effect: number | null; effect_label: string | null
  }
  table?: { headers: string[]; rows: (string | number | null)[][] } | null
  bars?: { label: string; value: number }[]
  scatter?: { x: number; y: number }[]
}

interface LabReport {
  dataset: { version: number; filename: string; date_min: string; date_max: string; excluded: number
    store_mapped: boolean; category_mapped: boolean } | null
  sections: Section[]
}

const tooltip = { background: 'var(--surface)', border: '1px solid var(--border)', borderRadius: 8 }
const axis = { stroke: 'var(--muted)', tick: { fontSize: 11 } }
const formatted = (value: number | null) => value === null ? '—' : units(value)
const pValue = (value: number | null) => value === null ? '—' : value < .0001 ? '< 0.0001' : value.toFixed(4)

function Visualization({ section }: { section: Section }) {
  if (section.scatter?.length) return <>
    <div className="da-chart" role="group" aria-label="Scatter plot of mean price and daily units">
      <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 540, height: 245 }}>
        <ScatterChart margin={{ top: 10, right: 18, bottom: 21, left: 0 }} accessibilityLayer>
          <CartesianGrid stroke="var(--border)" />
          <XAxis {...axis} type="number" name="Mean price" dataKey="x" tickFormatter={compact}
            label={{ value: 'Mean unit price', position: 'bottom', fill: 'var(--muted)', fontSize: 12 }} />
          <YAxis {...axis} type="number" name="Daily units" dataKey="y" tickFormatter={compact} width={58} />
          <Tooltip contentStyle={tooltip} formatter={value => units(Number(value))} />
          <Scatter data={section.scatter} fill="var(--accent)" isAnimationActive={false} />
        </ScatterChart>
      </ResponsiveContainer>
    </div>
    <details className="da-table-details"><summary>Inspect plotted price and unit values</summary>
      <Table headers={['Mean unit price', 'Daily units']} rows={section.scatter.map(point => [point.x, point.y])} />
    </details>
  </>
  const isCalendar = section.key === 'seasonality'
  const isCategory = section.key === 'categories'
  const valueIndex = isCalendar ? 2 : 1
  const supplied = isCalendar || isCategory ? section.table?.rows.flatMap(row => {
    const value = row[valueIndex]
    const label = isCalendar && typeof row[0] === 'number' ? monthLabel(row[0]) : row[0]
    return typeof label === 'string' && typeof value === 'number' ? [{ label, value }] : []
  }) : section.bars
  const measure = isCalendar ? 'Mean daily units' : isCategory ? 'Recorded units' : 'Observed days'
  if (supplied?.length) return <>
    <div className="da-chart" role="group" aria-label={isCalendar ? 'Mean daily units by month' : isCategory ? 'Recorded units by category' : 'Histogram of observed daily demand'}>
      <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 540, height: 245 }}>
        <BarChart data={supplied} margin={{ top: 10, right: 18, bottom: 0, left: 0 }} accessibilityLayer>
          <CartesianGrid vertical={false} stroke="var(--border)" strokeDasharray="4 5" />
          <XAxis {...axis} dataKey="label" minTickGap={22} />
          <YAxis {...axis} width={50} allowDecimals={isCalendar} tickFormatter={compact} />
          <Tooltip contentStyle={tooltip} />
          <Bar dataKey="value" name={measure} fill="var(--accent)" radius={[4, 4, 0, 0]} isAnimationActive={false} />
        </BarChart>
      </ResponsiveContainer>
    </div>
    {!section.table && <details className="da-table-details"><summary>Inspect distribution bins</summary>
      <Table headers={['Units range', 'Observed days']} rows={supplied.map(bin => [bin.label, bin.value])} />
    </details>}
  </>
  return null
}

function Table({ headers, rows, calendar = false }: {
  headers: string[]; rows: (string | number | null)[][]; calendar?: boolean
}) {
  return <div className="table-scroll da-table" role="region" aria-label={headers[0] + ' data'} tabIndex={0}>
    <table><thead><tr>{headers.map(header => <th key={header} scope="col">{header}</th>)}</tr></thead>
      <tbody>{rows.map((row, index) => <tr key={index}>{row.map((value, i) => {
        const text = typeof value === 'string' ? value : calendar && i === 0 && value !== null ? monthLabel(value) : formatted(value)
        return i === 0 ? <th key={i} scope="row">{text}</th> : <td key={i}>{text}</td>
      })}</tr>)}</tbody>
    </table>
  </div>
}

function Study({ section }: { section: Section }) {
  const test = section.inference
  const sign = test?.test === 'Exact paired sign test'
  return <section className="panel stat-study" aria-labelledby={`stat-${section.key}`}>
    <header className="panel-head"><div><h2 id={`stat-${section.key}`} tabIndex={-1}>{section.title}</h2><p>{section.question}</p></div>
      <span className="stat-pill">{test?.test ?? 'Descriptive'}</span>
    </header>
    <div className="stat-interpretation"><strong>{section.result}</strong><p>{section.interpretation}</p></div>
    {section.metrics.length > 0 && <dl className="stat-metrics">{section.metrics.map(metric =>
      <div key={metric.label}><dt>{metric.label}</dt><dd>{formatted(metric.value)}</dd></div>)}</dl>}
    {test?.test && <dl className="stat-metrics stat-inference">
      <div><dt>{sign ? 'Positive pairs' : 't-statistic'}</dt><dd>{formatted(test.statistic)}</dd></div>
      <div><dt>Two-sided p-value</dt><dd>{pValue(test.p)}</dd></div>
      <div><dt>95% CI · {test.interval_label}</dt><dd>{test.interval?.map(sign ? percent : units).join(' to ')}</dd></div>
      <div><dt>{test.effect_label}</dt><dd>{sign && test.effect !== null ? percent(test.effect) : formatted(test.effect)}</dd></div>
    </dl>}
    <Visualization section={section} />
    {section.table && <details className="da-table-details"><summary>Inspect source values</summary>
      <Table {...section.table} calendar={section.key === 'seasonality'} />
    </details>}
    <details className="da-table-details stat-method">
      <summary>Data, method, assumptions, and limitations</summary>
      {section.hypotheses && <div className="stat-hypotheses"><h3>Hypotheses</h3>
        <ul>{section.hypotheses.map(value => <li key={value}>{value}</li>)}</ul>
      </div>}
      <dl>{([['Data used', section.data], ['Method', section.method], ['Assumptions', section.assumptions], ['Limitations', section.limitations]]).map(([label, value]) =>
        <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
    </details>
  </section>
}

export default function StatisticalLab({ promotionOnly = false }: { promotionOnly?: boolean }) {
  const [data, setData] = useState<LabReport | null>(null)
  const [filters, setFilters] = useState<Filters>({})
  const [dates, setDates] = useState<Pick<Filters, 'start' | 'end'>>({})
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [dateError, setDateError] = useState('')
  const [revision, setRevision] = useState(0)
  const dataset = data?.dataset

  useEffect(() => {
    const controller = new AbortController()
    async function load() {
      try {
        const response = await fetch('/api/analytics/statistical', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(filters), signal: controller.signal,
        })
        if (!response.ok) throw new Error('The statistical report could not load. Check your filters and the active dataset.')
        const result: LabReport = await response.json()
        if (!controller.signal.aborted) setData(result)
      } catch (failure) {
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : 'The statistical report could not load.')
      } finally {
        if (!controller.signal.aborted) setLoading(false)
      }
    }
    void load()
    return () => controller.abort()
  }, [filters, revision])

  function begin() {
    setLoading(true)
    setError('')
  }

  function change(next: Filters) {
    begin()
    setFilters(next)
  }

  function reset() {
    setDates({})
    setDateError('')
    change({})
  }

  function apply(event: FormEvent) {
    event.preventDefault()
    const start = dates.start || undefined
    const end = dates.end || undefined
    const first = start || dataset?.date_min
    const last = end || dataset?.date_max
    if (first && last && first > last) {
      setDateError('Choose a start date on or before the end date.')
      return
    }
    setDateError('')
    change({ ...filters, start, end })
  }

  function filter(dimension: Dimension, value?: string) {
    change({ ...filters, [dimension]: value, ...(dimension === 'category' ? { product: undefined } : {}) })
  }

  const sections = data?.sections.filter(section => !promotionOnly || section.key === 'promotion') ?? []
  return <div className="demand-analytics stat-lab">
    <div className="overview-head da-heading">
      <div><h1>{promotionOnly ? 'Promotion Lab' : 'Statistical Intelligence Lab'}</h1><p>{promotionOnly
        ? 'Compare observed promotion and non-promotion sales using the existing statistical study.'
        : 'Compare recorded sales with explicit assumptions, effect sizes, and uncertainty.'}</p></div>
      {dataset && <div className="da-version"><Database size={17} aria-hidden />
        <div><strong>Active dataset · v{dataset.version}</strong><span title={dataset.filename}>{dataset.filename}</span></div>
        <button type="button" className="icon-button" aria-label="Refresh statistical report" disabled={loading}
          onClick={() => { begin(); setRevision(value => value + 1) }}><RefreshCw size={15} aria-hidden /></button>
      </div>}
    </div>
    {dataset && <section className="panel da-filters" aria-labelledby="stat-filters">
      <div className="da-filter-heading"><h2 id="stat-filters">Study filters</h2><button type="button" className="da-text-button" onClick={reset}>Reset filters</button></div>
      <div className="da-filter-grid">
        <form className="da-date-form" onSubmit={apply}>
          <label><span>Start date</span><input type="date" value={dates.start ?? dataset.date_min} onChange={event => setDates({ ...dates, start: event.target.value })} /></label>
          <label><span>End date</span><input type="date" value={dates.end ?? dataset.date_max} onChange={event => setDates({ ...dates, end: event.target.value })} /></label>
          <button className="button" type="submit">Apply dates</button>
        </form>
        <FacetFilter dimension="store" label="Store" version={dataset.version} filters={filters} enabled={dataset.store_mapped} onChange={value => filter('store', value)} />
        <FacetFilter dimension="category" label="Category" version={dataset.version} filters={filters} enabled={dataset.category_mapped} onChange={value => filter('category', value)} />
        <FacetFilter dimension="product" label="Product" version={dataset.version} filters={filters} enabled onChange={value => filter('product', value)} />
      </div>
      {dateError && <p className="da-status da-error" role="alert">{dateError}</p>}
    </section>}
    {loading && <p className="da-status" role="status">Calculating statistical report…</p>}
    {error && <p className="panel da-status da-error" role="alert">{error} <button type="button" className="da-text-button"
      onClick={() => { begin(); setRevision(value => value + 1) }}>Retry</button></p>}
    {!loading && !error && !dataset && <section className="panel empty">
      <span className="empty-icon"><FlaskConical size={25} aria-hidden /></span><h2>No active dataset</h2>
      <p>Validate and activate a retail CSV in Data Center to run these studies.</p><Link className="button" to="/data-center">Open Data Center</Link>
    </section>}
    {!loading && !error && dataset && !sections.length && <section className="panel empty">
      <h2>No sales records match</h2><p>Adjust the study filters to explore another selection.</p>
      <button type="button" className="button" onClick={reset}>Clear selection</button>
    </section>}
    {!error && sections.length > 0 && <>
      {promotionOnly ? <Link className="da-text-button" to="/statistical-lab">View all statistical studies</Link>
        : <nav className="panel stat-index" aria-label="Statistical studies">{sections.map(section =>
          <a key={section.key} href={`#stat-${section.key}`}>{section.title}</a>)}</nav>}
      <p className="da-method stat-note">Studies use valid sales records and observed periods.
        {dataset?.excluded ? ` ${units(dataset.excluded)} invalid required-field records were excluded across the active version.` : ''}</p>
      <div className="stat-grid" aria-busy={loading}>{sections.map(section => <Study section={section} key={section.key} />)}</div>
    </>}
  </div>
}
