import { useEffect, useState } from 'react'
import { percent, units, type Filters } from '../demand-analytics/api'

import { InventoryPolicy } from './InventoryPolicy'
import { StockReview } from './StockReview'
import { SupplierComparison } from './SupplierComparison'
import { FinancialReview } from './FinancialReview'
import { ExecutiveRecommendations } from './ExecutiveRecommendations'

const abcGrades = ['A', 'B', 'C'] as const
const xyzGrades = ['X', 'Y', 'Z'] as const
const settings = [
  ['abc_a', 'A cumulative cutoff', .8, .01, .99, .01],
  ['abc_b', 'B cumulative cutoff', .95, .01, .99, .01],
  ['xyz_x', 'X maximum CV', .5, 0, 100, .01],
  ['xyz_y', 'Y maximum CV', 1, .01, 100, .01],
  ['intermittent', 'Intermittent zero share', .4, .01, .99, .01],
  ['min_days', 'Minimum observed days', 28, 2, 365, 1],
  ['min_coverage', 'Minimum coverage', .7, .01, 1, .01],
] as const
const format = (value: number | null, formatter = units) => value === null ? '—' : formatter(value)
const identity = (row: Identity) => JSON.stringify([row.product, row.store])
const xyzReason = { zero_demand: 'Zero observed demand', insufficient_history: 'Insufficient history',
  intermittent: 'Intermittent demand', variability: 'Daily variability' }
const abcReason = { ranked: 'Ranked by value', missing_value: 'Missing valuation evidence', zero_value: 'No positive value' }

type Basis = 'revenue' | 'purchase_cost'
type Identity = { product: string; store: string | null }
type Cost = Identity & { unit_cost: string }
type Amount = { value: number; contribution: number | null; series: number }
type Row = Identity & {
  abc: typeof abcGrades[number] | null; xyz: typeof xyzGrades[number] | null
  value: number | null; contribution: number | null; cumulative_before: number | null; units: number
  abc_reason: keyof typeof abcReason; xyz_reason: keyof typeof xyzReason
  observed_days: number; missing_days: number; coverage: number; zero_share: number; cv: number | null
  unvalued_records: number
}
type Report = {
  start: string; end: string; rows: Row[]; total_value: number | null; value_source: string
  missing_value_series: number; insufficient_history_series: number; zero_demand_series: number; unclassified_series: number
  matrix: (Amount & { abc: string; xyz: string })[]
  categories: (Amount & { category: string | null; abc: Record<string, number>; xyz: Record<string, number> })[]
}
const defaults = Object.fromEntries(settings.map(([name, , initial]) => [name, String(initial)]))
const pageSize = 20

export function InventoryClassification({ version, filters, lookback, revision }: {
  version: number; filters: Filters; lookback: number; revision: number
}) {
  const [supplier, setSupplier] = useState<object>()
  const [reviewOpen, setReviewOpen] = useState(false)
  const [basis, setBasis] = useState<Basis>('revenue')
  const [draft, setDraft] = useState(defaults)
  const [thresholds, setThresholds] = useState(defaults)
  const [costs, setCosts] = useState<Record<string, Cost>>({})
  const [cost, setCost] = useState('')
  const [report, setReport] = useState<Report | null>(null)
  const [error, setError] = useState('')
  const [selected, setSelected] = useState('')
  const [cell, setCell] = useState('')
  const [page, setPage] = useState(0)
  const row = report?.rows.find(item => identity(item) === selected)
  const visible = report?.rows.filter(item => !cell || (item.abc ?? '') + (item.xyz ?? '') === cell) ?? []
  const currentPage = Math.min(page, Math.max(0, Math.ceil(visible.length / pageSize) - 1))

  useEffect(() => {
    const controller = new AbortController()
    const load = async () => {
      setReport(null); setError(''); setPage(0); setCell('')
      try {
        const response = await fetch('/api/insights/classification', {
          method: 'POST', signal: controller.signal, headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ version, ...filters, lookback, basis, thresholds,
            costs: basis === 'purchase_cost' ? Object.values(costs) : [] }),
        })
        const data = await response.json()
        if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail :
          (data.detail?.[0]?.msg ?? 'Classification could not be calculated.'))
        if (!controller.signal.aborted) setReport(data as Report)
      } catch (cause) {
        if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : 'Classification failed.')
      }
    }
    void load()
    return () => controller.abort()
  }, [version, filters, lookback, revision, basis, thresholds, costs])

  const peak = report ? Math.max(1, ...report.matrix.map(entry => entry.series)) : 1
  const contributions = report?.categories.filter((item): item is typeof item & { contribution: number } => item.contribution !== null)
    .sort((left, right) => right.contribution - left.contribution).slice(0, 8) ?? []

  return <><ExecutiveRecommendations
    key={JSON.stringify([filters, lookback, revision, basis, thresholds, costs, supplier])}
    scope={{ version, ...filters, lookback, basis, thresholds, costs: Object.values(costs), supplier }} />
    <section className="panel ins-results" aria-labelledby="ins-abc-xyz">
    <header className="panel-head"><div><h2 id="ins-abc-xyz">ABC–XYZ inventory classification</h2>
      <p>Rank exact product–store series by observed value and daily demand variability.</p></div>
      <label className="ins-picker"><span className="sr-only">ABC value basis</span>
        <select value={basis} onChange={e => setBasis(e.target.value as Basis)}>
          <option value="revenue">Recorded sales revenue</option><option value="purchase_cost">Entered purchase cost</option>
        </select></label></header>
    <details className="da-table-details"><summary>Classification thresholds and method</summary>
      <form className="ins-class-controls" onSubmit={e => { e.preventDefault(); setThresholds({ ...draft }) }}>
        {settings.map(([name, label, , min, max, step]) => <label key={name}>{label}
          <input required type="number" min={min} max={max} step={step} value={draft[name]}
            onChange={e => setDraft({ ...draft, [name]: e.target.value })} /></label>)}
        <button className="button" type="submit">Apply thresholds</button>
      </form>
      <p className="da-panel-note">ABC sorts positive values from largest to smallest. Equal values stay together and the cumulative share before their group determines its class. An exact cutoff starts the next class.</p>
      <p className="da-panel-note">XYZ uses the population coefficient of variation (CV) of observed daily units. CV equal to a cutoff stays in the lower-variability class. Sufficiently observed intermittent demand is Z. Missing dates are excluded from demand and counted against coverage.</p>
    </details>
    {error && <p className="da-panel-note" role="alert">{error}</p>}
    {!report && !error && <p className="da-panel-note" role="status">Calculating inventory classes…</p>}
    {report && <>
      <p className="da-panel-note">{report.start} to {report.end} · {report.value_source}.
        {' '}Contribution uses complete-valued series in this scope. Total {format(report.total_value)}.</p>
      {basis === 'purchase_cost' && <p className="da-panel-note">Open a product–store row to enter a purchase unit cost. Costs apply only to this analysis and reset when you leave Insights.</p>}
      {!report.rows.length ? <p className="da-panel-note">No observed series match this scope.</p> : <>
        <p className="da-panel-note">{report.unclassified_series} series lack a complete matrix class, including {report.missing_value_series} with missing value evidence,
          {' '}{report.insufficient_history_series} with insufficient observations and {report.zero_demand_series} with zero observed demand. Reasons can overlap.</p>
        <p className="da-panel-note">Stronger color indicates more classified series. Select a cell to filter the series table. Percentages show contribution to scoped value.</p>
        <div className="table-scroll da-table ins-table ins-heatmap" tabIndex={0} role="region" aria-label="ABC–XYZ matrix">
          <table><thead><tr><th scope="col">ABC / XYZ</th>{xyzGrades.map(grade => <th key={grade} scope="col">{grade}</th>)}</tr></thead>
            <tbody>{abcGrades.map(abc => <tr key={abc}><th scope="row">{abc}</th>{xyzGrades.map(xyz => {
              const bucket = report.matrix.find(entry => entry.abc === abc && entry.xyz === xyz)
              const code = abc + xyz
              return <td key={xyz}>{bucket?.series ? <button type="button" className="ins-heat-cell" aria-pressed={cell === code}
                aria-controls="ins-breakdown" aria-label={`${code}: ${bucket.series} series, ${bucket.contribution === null ? 'contribution unavailable' : percent(bucket.contribution) + ' contribution'}`}
                style={{ backgroundColor: `color-mix(in srgb, var(--accent) ${8 + 24 * bucket.series / peak}%, var(--surface))` }}
                onClick={() => { setCell(cell === code ? '' : code); setPage(0); setSelected('') }}>
                <strong>{units(bucket.series)}</strong><small>{format(bucket.contribution, percent)}</small></button> : <span className="ins-heat-empty" title="No classified series">—</span>}</td>
            })}</tr>)}</tbody></table>
        </div>
        {contributions.length > 0 && <figure className="ins-contribution" aria-label="Category contribution chart">
          <figcaption><strong>Category contributions</strong><span>Up to eight categories with available value share</span></figcaption>
          <ul>{contributions.map(item => <li key={JSON.stringify(item.category)}>
            <span>{item.category ?? 'Uncategorized'}</span>
            <span className="ins-bar-track" aria-hidden><span style={{ width: item.contribution * 100 + '%' }} /></span>
            <strong>{percent(item.contribution)}</strong>
          </li>)}</ul>
        </figure>}
        <details className="da-table-details"><summary>Category contribution and class counts</summary>
          <div className="table-scroll da-table ins-table" tabIndex={0} role="region" aria-label="Category contributions">
            <table><thead><tr><th scope="col">Category</th><th scope="col">Series</th><th scope="col">Value</th>
              <th scope="col">Contribution</th><th scope="col">A / B / C</th><th scope="col">X / Y / Z</th></tr></thead>
              <tbody>{report.categories.map(category => <tr key={JSON.stringify(category.category)}><th scope="row">{category.category ?? 'Uncategorized'}</th>
                <td>{category.series}</td><td>{units(category.value)}</td><td>{format(category.contribution, percent)}</td>
                <td>{abcGrades.map(grade => category.abc[grade] ?? 0).join(' / ')}</td>
                <td>{xyzGrades.map(grade => category.xyz[grade] ?? 0).join(' / ')}</td></tr>)}</tbody></table>
          </div><p className="da-panel-note">Value is allocated by transaction category. A series can appear in more than one category.</p>
        </details>
        <div className="ins-class-nav" id="ins-breakdown"><strong aria-live="polite">{cell ? cell + ' series' : 'Product–store breakdown'}</strong>
          {cell && <button type="button" className="da-text-button" onClick={() => { setCell(''); setPage(0) }}>Show all</button>}
          <button type="button" className="da-text-button" disabled={!currentPage} onClick={() => setPage(currentPage - 1)}>Previous</button>
          <span>{currentPage * pageSize + 1}–{Math.min(visible.length, (currentPage + 1) * pageSize)} of {visible.length}</span>
          <button type="button" className="da-text-button" disabled={(currentPage + 1) * pageSize >= visible.length} onClick={() => setPage(currentPage + 1)}>Next</button>
        </div>
        <div className="table-scroll da-table ins-table" tabIndex={0} role="region" aria-label="Product classification">
          <table><thead><tr><th scope="col">Product</th><th scope="col">Store</th><th scope="col">ABC</th><th scope="col">XYZ</th>
            <th scope="col">Value</th><th scope="col">Contribution</th><th scope="col">Observed days</th></tr></thead>
            <tbody>{visible.slice(currentPage * pageSize, (currentPage + 1) * pageSize).map(item => <tr key={identity(item)}>
              <th scope="row"><button type="button" className="da-text-button" aria-expanded={selected === identity(item)}
                onClick={() => { setSelected(selected === identity(item) ? '' : identity(item)); setCost(costs[identity(item)]?.unit_cost ?? '') }}>
                {item.product}</button></th><td>{item.store ?? '—'}</td><td>{item.abc ?? '—'}</td><td>{item.xyz ?? '—'}</td>
              <td>{format(item.value)}</td><td>{format(item.contribution, percent)}</td><td>{item.observed_days}</td></tr>)}</tbody></table>
        </div>
        {row && <section aria-label="Classification evidence" className="ins-class-evidence">
          <strong>{row.product}{row.store !== null && ' · ' + row.store}</strong>
          <p>{abcReason[row.abc_reason]} · {xyzReason[row.xyz_reason]} · {units(row.units)} units · {row.missing_days} missing days
            {' '}· {percent(row.coverage)} coverage · {percent(row.zero_share)} observed zero share · CV {format(row.cv)}
            {' '}· Cumulative value before rank {format(row.cumulative_before, percent)} · {row.unvalued_records} positive-unit records missing valuation</p>
          {basis === 'purchase_cost' && <form className="ins-class-controls" onSubmit={e => {
            e.preventDefault()
            setCosts({ ...costs, [identity(row)]: { product: row.product, store: row.store, unit_cost: cost } })
          }}><label>Purchase unit cost<input required type="number" min="0" max="100000" step=".01" value={cost}
            onChange={e => setCost(e.target.value)} /></label><button className="button" type="submit">Apply cost</button>
            {costs[identity(row)] && <button type="button" className="da-text-button" onClick={() => {
              const next = { ...costs }; delete next[identity(row)]; setCosts(next); setCost('')
            }}>Remove cost</button>}</form>}
          <InventoryPolicy key={identity(row)} scope={{ version, ...filters, lookback, basis, thresholds,
            costs: basis === 'purchase_cost' ? Object.values(costs) : [], target_product: row.product, target_store: row.store }} />
          <h3 className="ins-topic-heading">Supplier evidence</h3>
          <SupplierComparison key={JSON.stringify([row.product, row.store, filters.category])} version={version}
            product={row.product} store={row.store} category={filters.category} onCompared={setSupplier} />
          <h3 className="ins-topic-heading">Financial evidence</h3>
          <FinancialReview key={JSON.stringify([identity(row), filters.category, lookback, costs[identity(row)]?.unit_cost])}
            scope={{ version, product: row.product, store: row.store, category: filters.category, lookback, quote: costs[identity(row)] }} />
        </section>}
      </>}
    </>}
  </section>
    <details className="panel da-table-details" onToggle={event => setReviewOpen(event.currentTarget.open)}>
      <summary>Open dead-stock and overstock review</summary>
      {reviewOpen && <StockReview version={version} filters={filters} lookback={lookback} revision={revision} costs={costs} />}
    </details>
  </>
}
