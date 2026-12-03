import { useEffect, useState } from 'react'
import { amount, units, type Filters } from '../demand-analytics/api'

const controls = [
  ['dead_days', 'Consecutive zero-sales days', '60', 1, 365, '1'],
  ['slow_daily_units', 'Slow threshold · units/day', '.25', .001, 1000000, 'any'],
  ['min_coverage', 'Minimum observed fraction', '.8', .01, 1, '.01'],
  ['forecast_days', 'Overstock forecast days', '30', 7, 60, '1'],
] as const
const initial = Object.fromEntries(controls.map(([key, , value]) => [key, value]))
const labels: Record<string, string> = { dead_stock: 'Dead stock', slow_moving: 'Slow moving', overstock: 'Overstock' }
const value = (number: number | null) => number === null ? '—' : units(number)
const id = (row: { product: string; store: string | null }) => JSON.stringify([row.product, row.store])

type Row = {
  product: string; store: string | null; flags: string[]; stale_stock: boolean
  stock: { units: number | null; source_date: string | null; source_age_days: number | null; source_kind: string }
  observed_days: number; missing_days: number; zero_streak: number; daily_units: number | null
  forecast_units: number | null; forecast_note: string; days_coverage: number | null; excess_units: number | null
  coverage_basis: string | null; coverage_status: string; blocked_capital: number | null; unit_cost: number | null
  notes: string[]; actions: string[]
}
type Report = { start: string; as_of: string; rows: Row[]; total_series: number; next_offset: number | null }

export function StockReview({ version, filters, lookback, revision, costs }: {
  version: number; filters: Filters; lookback: number; revision: number
  costs: Record<string, { product: string; store: string | null; unit_cost: string }>
}) {
  const [draft, setDraft] = useState<Record<string, string>>(initial)
  const [thresholds, setThresholds] = useState<Record<string, string>>(initial)
  const [cursor, setCursor] = useState({ scope: '', offset: 0 })
  const [selected, setSelected] = useState('')
  const [report, setReport] = useState<Report | null>(null)
  const [error, setError] = useState('')
  const scope = JSON.stringify([version, filters, lookback, revision, thresholds, costs])
  const offset = cursor.scope === scope ? cursor.offset : 0
  const row = report?.rows.find(item => id(item) === selected)

  useEffect(() => {
    const controller = new AbortController()
    setReport(null); setError(''); setSelected('')
    async function load() {
      try {
        const response = await fetch('/api/insights/stock-review', {
          method: 'POST', signal: controller.signal, headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ version, ...filters, lookback, thresholds, costs: Object.values(costs), offset }),
        })
        const data = await response.json()
        if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : data.detail?.[0]?.msg ?? 'Stock review could not load.')
        if (!controller.signal.aborted) setReport(data as Report)
      } catch (cause) {
        if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : 'Stock review could not load.')
      }
    }
    void load()
    return () => controller.abort()
  }, [version, filters, lookback, revision, thresholds, costs, offset])

  return <section className="panel ins-results" aria-labelledby="ins-stock-review">
    <header className="panel-head"><div><h2 id="ins-stock-review">Dead stock and overstock</h2>
      <p>Review observed on-hand stock, recent sales and forecast coverage.</p></div></header>
    <details className="da-table-details"><summary>Stock review thresholds</summary>
      <form className="ins-class-controls" onSubmit={event => {
        event.preventDefault(); setThresholds({ ...draft })
      }}>
        {controls.map(([key, label, , min, max, step]) => <label key={key}>{label}
          <input required type="number" min={min} max={max} step={step} value={draft[key]}
            onChange={event => setDraft({ ...draft, [key]: event.target.value })} /></label>)}
        <button className="button" type="submit">Apply stock thresholds</button>
      </form>
      <p className="da-panel-note">Dead stock requires a consecutive streak of observed zero-sales days. Slow movement uses the average
        of observed days with sufficient coverage. Overstock compares verified stock with total forecast demand for the selected horizon.</p>
    </details>
    {error && <p className="da-panel-note" role="alert">{error}</p>}
    {!report && !error && <p className="da-panel-note" role="status">Checking stock evidence…</p>}
    {report && <>
      <p className="da-panel-note">{report.start} to {report.as_of} · {report.total_series} series.
        Enter purchase costs in the ABC–XYZ purchase-cost view to estimate blocked capital for matching series. Amounts share the quote currency.</p>
      {!report.rows.length ? <p className="da-panel-note">No product–store series match this scope.</p> : <>
        <div className="table-scroll da-table ins-table" tabIndex={0} role="region" aria-label="Stock exposure by product and store">
          <table><thead><tr><th scope="col">Product</th><th scope="col">Store</th><th scope="col">Findings</th>
            <th scope="col">On hand</th><th scope="col">Excess</th><th scope="col">Days of coverage</th><th scope="col">Blocked capital</th></tr></thead>
            <tbody>{report.rows.map(item => <tr key={id(item)}>
              <th scope="row"><button type="button" className="da-text-button" aria-expanded={selected === id(item)}
                onClick={() => setSelected(selected === id(item) ? '' : id(item))}>{item.product}</button></th>
              <td>{item.store ?? '—'}</td><td>{[
                ...item.flags.map(flag => labels[flag]), ...(item.stale_stock ? ['Stale stock'] : []),
                ...(item.stock.units === null && !item.stale_stock ? ['Stock unavailable'] : []),
                ...(item.forecast_units === null ? ['Forecast insufficient'] : []),
              ].join(' · ') || 'No flag'}</td>
              <td>{value(item.stock.units)}{item.stock.source_kind === 'simulated' && ' · Simulated'}</td>
              <td>{value(item.excess_units)}</td><td>{item.coverage_status === 'zero_rate' ? 'Zero demand rate' :
                item.days_coverage === null ? '—' : value(item.days_coverage) + (item.coverage_basis === 'forecast' ? ' forecast' : ' historical')}</td>
              <td>{item.blocked_capital === null ? '—' : amount(item.blocked_capital)}</td>
            </tr>)}</tbody></table>
        </div>
        <div className="ins-class-nav">
          <button type="button" className="da-text-button" disabled={offset === 0} onClick={() => setCursor({ scope, offset: Math.max(0, offset - 20) })}>Previous stock page</button>
          <span>{offset + 1}–{offset + report.rows.length} of {report.total_series}</span>
          <button type="button" className="da-text-button" disabled={report.next_offset === null}
            onClick={() => setCursor({ scope, offset: report.next_offset ?? 0 })}>Next stock page</button>
        </div>
        {row && <section className="ins-class-evidence" aria-label="Stock review evidence">
          <strong>{row.product}{row.store !== null && ' · ' + row.store}</strong>
          <p>{row.stock.source_kind === 'ledger' ? 'Ledger reconciled through' : 'Snapshot'} {row.stock.source_date ?? 'unavailable'}{row.stock.source_age_days !== null && ' · ' + row.stock.source_age_days + ' days before assessment'}.
            {' '}{row.observed_days} observed sales days · {row.missing_days} missing days · {row.zero_streak} confirmed trailing zero days · {value(row.daily_units)} units per observed day.</p>
          <p>Forecast demand {value(row.forecast_units)} · {row.forecast_note}
            {' '}Purchase cost {row.unit_cost === null ? 'unavailable' : amount(row.unit_cost) + ' per unit, entered quote'}.</p>
          {row.notes.map(note => <p key={note}>{note}</p>)}
          {row.actions.length > 0 && <ul>{row.actions.map(action => <li key={action}>{action}</li>)}</ul>}
        </section>}
      </>}
    </>}
  </section>
}
