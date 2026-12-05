import { useSession } from './SessionGate'
import { EvidenceState } from './ui/PageState'
import { formatTimestamp, formatValue, number as formatNumber, percent as formatPercent } from './ui/format'
import { StatusTag } from './ui/Workflow'
import { TableRegion } from './ui/TableRegion'
import { useEffect, useState, type FormEvent } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useReadOnly } from './capabilities'
import DecisionOutcome from './DecisionOutcome'
import './demand-analytics/demand.css'
import './command-center.css'

const categoryLinks: Record<string, string> = { alert: '/alerts', decision: '/decisions', outcome: '/decisions',
  monitoring: '/command-center', report: '/reports', procurement: '/replenishment' }
type Event = { id: string; category: string; at: string; state: string; description: string; product: string | null;
  store: string | null; version: number | null; reference: string }
type Duration = { seconds: number | null; sample_count: number }
type History = {
  scope: { start: string; end: string }; rows: Event[]; next_offset: number | null
  summary: { alert_cohort: { opened: number; recurrent: number; response: Duration; resolution: Duration } | null
    approvals: { approved: number; rejected: number; rate: number | null } }
  forecast: { inspected_runs: number; limited: boolean; rows: { run_id: string; model: string; product: string;
    store: string | null; version: number; first: string; last: string; observations: number; mae: number; rmse: number;
    wape: number | null; bias: number; artifact_version: string }[] }
}
const number = (value: number | null) => value === null ? 'Unavailable' : formatNumber(value, 2)
const percent = (value: number | null) => formatValue(value, formatPercent)
const duration = (value: Duration) => value.seconds === null ? 'Unavailable' : number(value.seconds / 3600) + ' h · ' + value.sample_count + ' alerts'

export default function OperationalHistory() {
  const readOnly = useReadOnly()
  const { can } = useSession()
  const [params, setParams] = useSearchParams()
  const decision = params.get('decision')
  const [filters, setFilters] = useState('')
  const [offset, setOffset] = useState(0)
  const [history, setHistory] = useState<History | null>(null)
  const [revision, refresh] = useState(0)
  const [busy, setBusy] = useState(true)
  const [error, setError] = useState('')
  const [exportError, setExportError] = useState('')
  useEffect(() => {
    if (readOnly) return
    const controller = new AbortController()
    setBusy(true); setError('')
    void (async () => {
      try {
        const response = await fetch('/api/operations?' + filters + '&offset=' + offset, { signal: controller.signal })
        const data = await response.json()
        if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : 'History could not load. Check the reporting dates.')
        if (!controller.signal.aborted) setHistory(data)
      } catch (cause) {
        if (!controller.signal.aborted) { setError(cause instanceof Error ? cause.message : 'History could not load.'); setHistory(null) }
      } finally {
        if (!controller.signal.aborted) setBusy(false)
      }
    })()
    return () => controller.abort()
  }, [readOnly, filters, offset, revision])

  function apply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const query = new URLSearchParams()
    new FormData(event.currentTarget).forEach((value, key) => { if (value) query.set(key, String(value)) })
    setOffset(0); setFilters(query.toString()); setExportError('')
  }

  async function exportCsv() {
    setExportError('')
    try {
      const response = await fetch('/api/operations/csv?' + filters)
      if (!response.ok) throw Error((await response.json()).detail || 'Export failed.')
      const url = URL.createObjectURL(await response.blob())
      const anchor = document.createElement('a')
      anchor.href = url; anchor.download = 'stockwise-operational-history.csv'
      anchor.click()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch (cause) {
      setExportError(cause instanceof Error ? cause.message : 'Export failed.')
    }
  }

  if (readOnly) return <section className="panel cc-card"><h1>Operational History</h1><p>Available in a writable workspace.</p></section>
  const cohort = history?.summary.alert_cohort
  const approvals = history?.summary.approvals
  return <div className="demand-analytics command-center">
    <header className="overview-head da-heading"><div><h1>Operational History</h1>
      <p>Review audit events and link evidence of completed work to approved decisions.</p></div></header>
    {decision && <DecisionOutcome key={decision} id={decision} onLink={() => refresh(value => value + 1)} />}
    <section className="panel cc-card" aria-label="History filters">
      <form className="cc-filters operations-filters" onSubmit={apply}>
        <label>Event category<select name="category"><option value="">All events</option>
          {Object.keys(categoryLinks).map(category => <option key={category}>{category}</option>)}</select></label>
        <label>From (UTC)<input type="date" name="start" /></label>
        <label>Through (UTC)<input type="date" name="end" /></label>
        <label>History product ID<input name="product" maxLength={4096} /></label>
        <label>History store ID<input name="store" maxLength={4096} /></label>
        <button className="button" disabled={busy}>Apply history filters</button>
      </form>
      <p>Default period is 30 days. Scoped runs match the saved job filters. Procurement events are shown once per audit record.</p>
      <button className="button" disabled={busy || !history || !can('export')} onClick={() => void exportCsv()}>Export history CSV</button>
      {exportError && <p role="alert">{exportError}</p>}
    </section>
    {busy && <EvidenceState kind="loading">Loading operational history…</EvidenceState>}
    {error && <p role="alert">{error} <button className="da-text-button" onClick={() => refresh(value => value + 1)}>Retry</button></p>}
    {history && <>
      <section className="panel cc-card" aria-label="Operational metrics">
        <h2>Operational metrics</h2>
        <p>{history.scope.start} to {history.scope.end} (UTC). Metrics use date and scope filters.</p>
        <div className="cc-kpis">
          <div><strong>Mean alert response</strong><p>{cohort ? duration(cohort.response) : 'Unavailable'}</p></div>
          <div><strong>Mean alert resolution</strong><p>{cohort ? duration(cohort.resolution) : 'Unavailable'}</p></div>
          <div><strong>Recurring occurrences</strong><p>{cohort ? cohort.recurrent + ' of ' + cohort.opened + ' opened' : 'Narrow the alert cohort'}</p></div>
          <div><strong>Approval rate</strong><p>{approvals && percent(approvals.rate)} · {approvals?.approved} approved / {approvals?.rejected} rejected</p></div>
        </div>
        <p>Response is the first operator transition. Resolution is the first resolved transition. Both use alerts opened in the period and responses recorded by its end.</p>
      </section>
      <section className="panel cc-card" aria-label="Operational timeline">
        <h2>Operational timeline</h2>
        {!history.rows.length ? <EvidenceState kind="empty">No events match the selected filters.</EvidenceState> : <TableRegion className="da-table operations-timeline" label="Operational events table">
          <table><thead><tr><th>Display time</th><th>Category</th><th>Event</th><th>Recorded scope</th><th>Evidence</th></tr></thead>
            <tbody>{history.rows.map(row => <tr key={row.category + row.id}>
              <td><time dateTime={row.at}>{formatTimestamp(row.at)}</time></td><td>{row.category}</td>
              <td><StatusTag value={row.state} /> · {row.description}</td>
              <td>{row.product || row.store ? (row.product ?? 'All products') + ' / ' + (row.store ?? '—') : 'Workspace or document'}
                {row.version !== null && <small>Dataset v{row.version}</small>}</td>
              <td>{row.category === 'decision' || row.category === 'outcome' ?
                <button className="da-text-button" onClick={() => setParams({ decision: row.reference })}>Review outcome</button> :
                <Link to={categoryLinks[row.category]}>Open workspace</Link>}
                <small>{row.reference}</small></td>
            </tr>)}</tbody></table>
        </TableRegion>}
        {offset > 0 && <button className="button" onClick={() => setOffset(offset - 50)}>Previous events</button>}
        {history.next_offset !== null && <button className="button" onClick={() => setOffset(history.next_offset!)}>Next events</button>}
      </section>
      <section className="panel cc-card" aria-label="Observed forecast performance">
        <h2>Observed forecast performance</h2>
        <p>Recorded holdout observations from completed runs in this period. These are backtest results. Live forecast outcomes require separate dated evidence.</p>
        {history.forecast.limited && <p>Showing evidence from the latest 30 scoped runs.</p>}
        {!history.forecast.rows.length ? <p>No compatible holdout evidence.</p> : <TableRegion className="da-table" label="Observed forecast performance table">
          <table><thead><tr><th>Series and model</th><th>Holdout dates</th><th>Observations</th><th>MAE</th><th>RMSE</th><th>WAPE</th><th>Bias</th></tr></thead>
            <tbody>{history.forecast.rows.map(row => <tr key={row.run_id}><th scope="row">{row.product} / {row.store ?? 'Storeless'}
              <small>{row.model} · Dataset v{row.version} · artifact {row.artifact_version.slice(0, 8)}</small></th>
              <td>{row.first} to {row.last}</td><td>{row.observations}</td><td>{number(row.mae)}</td>
              <td>{number(row.rmse)}</td><td>{percent(row.wape)}</td><td>{number(row.bias)}</td></tr>)}</tbody>
          </table>
        </TableRegion>}
        <Link to="/model-lab">Open Model Lab</Link>
      </section>
    </>}
  </div>
}
