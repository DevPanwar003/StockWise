import { useEffect, useMemo, useState, type FormEvent } from 'react'
import { CalendarClock, Database, Layers3, Table2 } from 'lucide-react'
import { Link } from 'react-router-dom'
import { TableRegion } from '../ui/TableRegion'
import { FacetFilter } from '../demand-analytics/FacetFilter'
import { percent, units, type Filters } from '../demand-analytics/api'
import '../demand-analytics/demand.css'
import './studio.css'

type Group = 'history' | 'temporal' | 'business'
type Value = number | string | boolean | null
type Mode = 'history' | 'future'

interface Query extends Filters {
  mode: Mode; as_of?: string; horizon?: number; offset: number; version?: number
}

interface Definition {
  key: string; label: string; group: Group; description: string; configured: boolean
  available: number; missing: number; coverage: number | null
}

interface FeatureRow {
  date: string; as_of: string | null; history_date: string | null
  observed_target: number | null; features: Record<string, Value>
}

interface StudioResponse {
  dataset: {
    version: number; filename: string; date_min: string; date_max: string; store_mapped: boolean
    holiday_calendar: { start: string; end: string } | null
  } | null
  report: { rows: FeatureRow[]; total: number; next_offset: number | null; features: Definition[] } | null
}

const PAGE_SIZE = 25
const initial: Query = { mode: 'history', offset: 0 }
const groups = [
  { key: 'history', name: 'Demand history' }, { key: 'temporal', name: 'Calendar' }, { key: 'business', name: 'Business context' },
] as const

const columnGroups = [
  { key: 'lags', name: 'Demand lags', matches: (column: Definition) => column.key.startsWith('lag_') },
  { key: 'rolling', name: 'Rolling demand', matches: (column: Definition) => column.key.startsWith('rolling_') },
  { key: 'trend', name: 'Trend', matches: (column: Definition) => column.group === 'history' && !/^(lag|rolling)_/.test(column.key) },
  { key: 'calendar', name: 'Calendar', matches: (column: Definition) => column.group === 'temporal' },
  { key: 'business', name: 'Business context', matches: (column: Definition) => column.group === 'business' },
  { key: 'trace', name: 'Cutoff evidence', matches: () => false },
] as const

function valueText(value: Value) {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  return typeof value === 'number' ? units(value) : value
}

function FeatureTable({ data, columns, query, trace, onPage, onPreview }: {
  data: NonNullable<StudioResponse['report']>; columns: Definition[]; query: Query; trace: boolean
  onPage: (offset: number) => void; onPreview: (row: FeatureRow) => void
}) {
  return <>
    <TableRegion className="da-table fs-data-table" label="Engineered feature data">
      <table><thead><tr>
        <th scope="col">Target date / series</th>
        {trace && <><th scope="col">Cutoff</th><th scope="col">Last observation</th></>}
        {columns.filter(column => column.key !== 'product' && column.key !== 'store').map(column =>
          <th scope="col" title={column.description} key={column.key}>{column.label}</th>)}
        {query.mode === 'history' && <><th scope="col" className="fs-label">Observed target</th><th scope="col">Action</th></>}
      </tr></thead>
        <tbody>{data.rows.map(row => <tr key={JSON.stringify([row.date, row.features.product, row.features.store])}>
          <th scope="row" aria-label={row.date}><strong>{row.date}</strong><small>{valueText(row.features.product)} / {row.features.store ?? 'Storeless'}</small></th>
          {trace && <><td>{valueText(row.as_of)}</td><td>{valueText(row.history_date)}</td></>}
          {columns.filter(column => column.key !== 'product' && column.key !== 'store').map(column => {
            const value = row.features[column.key]
            const missing = !column.configured ? 'Source unavailable' : 'No eligible value at this cutoff'
            return <td key={column.key} title={value == null ? missing : String(value)}>{value == null
              ? <><span aria-hidden>—</span><span className="sr-only">{missing}</span></> : valueText(value)}</td>
          })}
          {query.mode === 'history' && <><td className="fs-label">{valueText(row.observed_target)}</td>
            <td><button type="button" className="da-text-button" onClick={() => onPreview(row)}>Preview future</button></td></>}
        </tr>)}</tbody>
      </table>
    </TableRegion>
    <div className="da-pager" aria-label="Feature pagination">
      <button className="button" type="button" disabled={query.offset === 0} onClick={() => onPage(Math.max(0, query.offset - PAGE_SIZE))}>Previous rows</button>
      <span aria-live="polite">Page {units(Math.floor(query.offset / PAGE_SIZE) + 1)} of {units(Math.ceil(data.total / PAGE_SIZE))}
        {' · '}{units(query.offset + 1)}–{units(query.offset + data.rows.length)} of {units(data.total)} rows</span>
      <button className="button" type="button" disabled={data.next_offset === null} onClick={() => { if (data.next_offset !== null) onPage(data.next_offset) }}>Next rows</button>
    </div>
  </>
}

function FeatureRegistry({ features, total }: { features: Definition[]; total: number }) {
  const unavailable = features.filter(feature => !feature.configured).length
  const incomplete = features.filter(feature => feature.configured && feature.missing > 0).length
  const complete = features.filter(feature => feature.configured && feature.coverage === 1).length
  return <section className="panel" aria-labelledby="fs-availability">
    <header className="panel-head"><div><h2 id="fs-availability">Availability and feature registry</h2>
      <p>Coverage across {units(total)} rows in this run, including rows outside the current page.</p></div><Layers3 size={18} aria-hidden /></header>
    <dl className="fs-coverage" aria-label="Feature coverage summary">
      <div><dt>Complete coverage</dt><dd>{units(complete)}</dd></div>
      <div><dt>Configured with missing values</dt><dd>{units(incomplete)}</dd></div>
      <div><dt>Unconfigured sources</dt><dd>{units(unavailable)}</dd></div>
    </dl>
    <div className="table-scroll da-table fs-registry" tabIndex={0} role="region" aria-label="Feature availability data">
      <table><thead><tr><th scope="col">Feature</th><th scope="col">Definition</th><th scope="col">Available</th>
        <th scope="col">Missing</th><th scope="col">Coverage</th></tr></thead>
        <tbody>{groups.flatMap(group => [
          <tr key={group.key} className="fs-registry-group"><th colSpan={5} scope="colgroup">{group.name}</th></tr>,
          ...features.filter(feature => feature.group === group.key).map(feature => <tr key={feature.key}>
            <th scope="row"><strong>{feature.label}</strong><code>{feature.key}</code></th>
            <td>{feature.description}</td><td>{units(feature.available)}</td><td>{units(feature.missing)}</td>
            <td>{!feature.configured ? <span className="fs-muted">Source unavailable</span>
              : feature.coverage === null ? '—' : <>
                <meter min={0} max={1} value={feature.coverage} aria-label={feature.label + ' coverage'} />
                <span>{percent(feature.coverage)}</span>
              </>}</td>
          </tr>),
        ])}</tbody>
      </table>
    </div>
  </section>
}

export default function FeatureStudio() {
  const [query, setQuery] = useState<Query>(initial)
  const [draft, setDraft] = useState<Query>(initial)
  const [data, setData] = useState<StudioResponse | null>(null)
  const [group, setGroup] = useState<(typeof columnGroups)[number]['key']>('lags')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [formError, setFormError] = useState('')
  const dataset = data?.dataset
  const { start, end, product, store } = draft
  const facets = useMemo<Filters>(() => ({
    start: start && (!end || start <= end) ? start : undefined,
    end: end && (!start || start <= end) ? end : undefined,
    product, store,
  }), [start, end, product, store])

  useEffect(() => {
    const controller = new AbortController()
    async function fetchReport() {
      try {
        const response = await fetch('/api/features/studio', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ ...query, limit: PAGE_SIZE }), signal: controller.signal,
        })
        const payload = response.headers.get('content-type')?.includes('application/json') ? await response.json() : null
        if (!response.ok || !payload) {
          throw new Error(typeof payload?.detail === 'string' ? payload.detail : 'Feature generation could not load. Check your selection and the API.')
        }
        if (!controller.signal.aborted) setData(payload)
      } catch (failure) {
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : 'Feature generation could not load.')
      } finally {
        if (!controller.signal.aborted) setLoading(false)
      }
    }
    void fetchReport()
    return () => controller.abort()
  }, [query])

  function run(change: Query) {
    setLoading(true)
    setError('')
    setQuery({ ...change })
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    const next = { ...draft, offset: 0 }
    if (next.mode === 'future') {
      if (!next.product?.trim() || (dataset?.store_mapped && !next.store?.trim())) {
        setFormError('Enter the exact product ID and, if mapped, store ID.')
        return
      }
    } else {
      const start = next.start || dataset?.date_min
      const end = next.end || dataset?.date_max
      if (start && end && start > end) { setFormError('Choose a start date on or before the end date.'); return }
    }
    setFormError('')
    run(next.mode === 'history'
      ? { mode: 'history', start: next.start || undefined, end: next.end || undefined, product: next.product, store: next.store, offset: 0 }
      : { mode: 'future', product: next.product, store: next.store, as_of: next.as_of || undefined, horizon: next.horizon ?? 7, offset: 0 })
  }

  function preview(row: FeatureRow) {
    const next: Query = {
      mode: 'future', as_of: row.date, horizon: 7, offset: 0,
      product: String(row.features.product), store: typeof row.features.store === 'string' ? row.features.store : undefined,
    }
    setDraft(next)
    setFormError('')
    if (!dataset?.store_mapped || next.store) run(next)
    else setFormError('This row has no known store. Enter a store ID to preview a specific series.')
    document.getElementById('fs-controls')?.focus()
  }

  const report = data?.report
  return <div className="demand-analytics feature-studio">
    <div className="overview-head da-heading">
      <div><h1>Feature Engineering Studio</h1><p>Inspect forecasting inputs and the observations available at each cutoff.</p></div>
      {dataset && <div className="da-version"><Database size={17} aria-hidden />
        <div><strong>Active dataset · v{dataset.version}</strong><span title={dataset.filename}>{dataset.filename}</span></div>
      </div>}
    </div>
    {dataset && <section id="fs-controls" className="panel da-filters" tabIndex={-1} aria-labelledby="fs-controls-title">
      <div className="da-filter-heading"><h2 id="fs-controls-title">Generation settings</h2>
        <button type="button" className="da-text-button" onClick={() => { setDraft(initial); setFormError(''); run(initial) }}>Reset</button>
      </div>
      <div className="fs-segment" role="group" aria-label="Feature generation mode">
        <button type="button" aria-pressed={draft.mode === 'history'} onClick={() => { setFormError(''); setDraft({ ...draft, mode: 'history' }) }}>Historical rows</button>
        <button type="button" aria-pressed={draft.mode === 'future'} onClick={() => { setFormError(''); setDraft({ ...draft, mode: 'future' }) }}>Future preview</button>
      </div>
      <form className="fs-form" onSubmit={submit}>
        {draft.mode === 'history' ? <>
          <label><span>Start date</span><input type="date" value={draft.start ?? dataset.date_min}
            onChange={event => setDraft({ ...draft, start: event.target.value })} /></label>
          <label><span>End date</span><input type="date" value={draft.end ?? dataset.date_max}
            onChange={event => setDraft({ ...draft, end: event.target.value })} /></label>
          <FacetFilter dimension="store" label="Store" version={dataset.version} filters={facets} enabled={dataset.store_mapped}
            onChange={store => setDraft({ ...draft, store })} />
          <FacetFilter dimension="product" label="Product" version={dataset.version} filters={facets} enabled
            onChange={product => setDraft({ ...draft, product })} />
        </> : <>
          <label><span>As-of date</span><input type="date" value={draft.as_of ?? dataset.date_max}
            onChange={event => setDraft({ ...draft, as_of: event.target.value })} /></label>
          <label><span>Horizon (days)</span><input type="number" min={1} max={90} required value={Number.isNaN(draft.horizon) ? '' : draft.horizon ?? 7}
            onChange={event => setDraft({ ...draft, horizon: event.target.valueAsNumber })} /></label>
          <label><span>Product ID</span><input type="text" value={draft.product ?? ''} maxLength={4096}
            onChange={event => setDraft({ ...draft, product: event.target.value })} /></label>
          {dataset.store_mapped && <label><span>Store ID</span><input type="text" value={draft.store ?? ''} maxLength={4096}
            onChange={event => setDraft({ ...draft, store: event.target.value })} /></label>}
        </>}
        <button type="submit" className="button fs-run" disabled={loading}><CalendarClock size={16} aria-hidden /> Generate features</button>
      </form>
      <p className="fs-muted fs-scope-note">{draft.mode === 'history'
        ? 'The date range limits the displayed rows. Earlier observations can still supply their history.'
        : 'Each date in the horizon uses the same cutoff. Enter an existing or new series ID to check its available inputs.'}</p>
      {formError && <p role="alert" className="da-status da-error">{formError}</p>}
    </section>}

    {loading && <p className="da-status" role="status">Generating point-in-time features…</p>}
    {error && <p className="panel da-status da-error" role="alert">{error} <button type="button" className="da-text-button" onClick={() => run(query)}>Retry</button></p>}
    {!loading && !error && data && !dataset && <section className="panel empty">
      <span className="empty-icon"><Table2 size={24} aria-hidden /></span><h2>No active dataset</h2>
      <p>Upload, validate, and activate a retail CSV in Data Center to generate features.</p>
      <Link className="button" to="/data-center">Open Data Center</Link>
    </section>}
    {!loading && !error && report && <div className="fs-results">
      <section className="panel" aria-labelledby="fs-data">
        <header className="panel-head"><div><h2 id="fs-data">Generated feature table</h2>
          <p>{query.mode === 'history' ? 'Historical rows · the observed target is a separate training label' : 'Future preview · target values are unavailable'}</p></div>
          <span className="fs-pill">{units(report.total)} rows</span>
        </header>
        <div className="fs-segment fs-segment-table" role="group" aria-label="Feature table columns">
          {columnGroups.map(item => <button key={item.key} type="button" aria-pressed={group === item.key} onClick={() => setGroup(item.key)}>{item.name}</button>)}
        </div>
        {!report.rows.length ? <p className="da-panel-note">No rows match this run. Adjust the scope and generate again.</p>
          : <FeatureTable data={report} columns={report.features.filter(feature => columnGroups.find(item => item.key === group)?.matches(feature))} query={query} trace={group === 'trace'}
            onPage={offset => run({ ...query, offset, version: dataset?.version })} onPreview={preview} />}
        <p className="da-panel-note">Dashes mark unavailable inputs. A source can be unconfigured, or an observation can be missing or ineligible at the cutoff. Recorded zeros stay visible.
          {dataset?.holiday_calendar ? ` Holiday calendar coverage · ${dataset.holiday_calendar.start} to ${dataset.holiday_calendar.end}.` : ' No holiday calendar is configured.'}</p>
      </section>
      <FeatureRegistry features={report.features} total={report.total} />
    </div>}
  </div>
}
