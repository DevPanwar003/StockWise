import { CurrencySelect } from './ui/CurrencySelect'
import { formatTimestamp } from './ui/format'
import { EvidenceState } from './ui/PageState'
import { StatusTag, WorkflowNav } from './ui/Workflow'
import { TableRegion } from './ui/TableRegion'
import { useEffect, useState, type FormEvent } from 'react'
import { useSession } from './SessionGate'
import { useReadOnly } from './capabilities'
import ReportPreview, { type Snapshot } from './ReportPreview'
import './demand-analytics/demand.css'
import './command-center.css'
import './reports.css'

const cadences = ['daily', 'weekly', 'monthly'] as const
type Cadence = typeof cadences[number]
type Schedule = { enabled: boolean; hour_utc: number; minute_utc: number; product: string | null; store: string | null
  currency: string | null; confirmed_sales_currency: boolean }
type Schedules = Record<Cadence, { schedule: Schedule; next_at: string | null }>
type Run = { id: number; cadence: Cadence; status: string; trigger: string; queued_at: string; period_start: string | null
  period_end: string | null; result: { report_id: number; duplicate?: boolean } | null; error: string | null
  scope: { product: string | null; store: string | null } }
const active = ['queued', 'running', 'retrying']
const local = (value: string | null) => value ? formatTimestamp(value) : '—'

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch('/api/reports' + path, init)
  const data = await response.json()
  if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : data.detail?.[0]?.msg ?? 'Report request failed.')
  return data
}

export default function ReportCenter() {
  const readOnly = useReadOnly()
  const { can } = useSession()
  const [cadence, setCadence] = useState<Cadence>('daily')
  const [schedules, setSchedules] = useState<Schedules | null>(null)
  const [dirty, setDirty] = useState(false)
  const [filters, setFilters] = useState('')
  const [offset, setOffset] = useState(0)
  const [history, setHistory] = useState<{ rows: Run[]; next_offset: number | null } | null>(null)
  const [preview, setPreview] = useState<Snapshot | null>(null)
  const [revision, reload] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  useEffect(() => {
    if (readOnly) return
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout>
    async function poll() {
      try {
        const [list, settings] = await Promise.all([
          api<{ rows: Run[]; next_offset: number | null }>('?' + filters + '&offset=' + offset, { signal: controller.signal }),
          api<Schedules>('/schedules', { signal: controller.signal }),
        ])
        if (!controller.signal.aborted) { setHistory(list); setSchedules(settings) }
      } catch (cause) {
        if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : 'Reports could not load.')
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(poll, 4000)
      }
    }
    void poll()
    return () => { controller.abort(); clearTimeout(timer) }
  }, [readOnly, filters, offset, revision])

  async function perform(action: () => Promise<void>) {
    setBusy(true); setError(''); setNotice('')
    try { await action() } catch (cause) { setError(cause instanceof Error ? cause.message : 'Report request failed.') }
    finally { setBusy(false) }
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    const [hour, minute] = String(fields.get('time')).split(':').map(Number)
    void perform(async () => {
      await api('/schedules/' + cadence, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({
        enabled: fields.has('enabled'), hour_utc: hour, minute_utc: minute, product: fields.get('product') || null,
        store: fields.get('store') || null, currency: String(fields.get('currency') ?? '').toUpperCase() || null,
        confirmed_sales_currency: fields.has('confirmed'),
      }) })
      setDirty(false); setNotice('Schedule saved.'); reload(value => value + 1)
    })
  }
  if (readOnly) return <section className="panel cc-card"><h1>Report Center</h1><p>Available in a writable workspace.</p></section>
  const chosen = schedules?.[cadence]
  const schedule = chosen?.schedule
  const time = schedule && [schedule.hour_utc, schedule.minute_utc].map(value => String(value).padStart(2, '0')).join(':')
  return <div className="demand-analytics command-center report-center">
    <header className="overview-head da-heading"><div><h1>Report Center</h1>
      <p>Generate a snapshot for the last completed day, Monday–Sunday week, or calendar month. Dates use UTC. Stock and forecasts are checked when the report is generated.</p></div></header>
    {error && <EvidenceState kind="error">{error}</EvidenceState>}
    {notice && <p role="status">{notice}</p>}
    <WorkflowNav sections={[
      ...(preview ? [['report-preview', 'Current preview']] as const : []), ['report-schedule', 'Schedule'], ['report-history', 'History'],
    ]} />
    {!preview && !filters && offset === 0 && history?.rows.some(run => run.result) &&
      <button className="button" type="button" disabled={busy} onClick={() => void perform(async () => {
        const latest = history.rows.find(run => run.result)
        if (latest) setPreview(await api<Snapshot>('/' + latest.id))
      })}>View latest completed report</button>}
    {preview && <ReportPreview report={preview} />}
    <section className="panel cc-card workflow-target" id="report-schedule" aria-label="Report schedule">
      <h2>Report schedule</h2>
      <label>Schedule frequency<select value={cadence} onChange={event => { setCadence(event.target.value as Cadence); setDirty(false) }}>
        {cadences.map(item => <option key={item}>{item}</option>)}</select></label>
      {schedule ? <>
        <form key={cadence} className="cc-filters" onSubmit={save} onChange={() => setDirty(true)}>
          <label className="cc-check"><input type="checkbox" name="enabled" defaultChecked={schedule.enabled} /> Enable report schedule</label>
          <label>Run time (UTC)<input type="time" name="time" defaultValue={time} required /></label>
          <label>Report product ID<input name="product" maxLength={4096} defaultValue={schedule.product ?? ''} /></label>
          <label>Report store ID<input name="store" maxLength={4096} defaultValue={schedule.store ?? ''} /></label>
          <label>Report currency<CurrencySelect name="currency" defaultValue={schedule.currency ?? ''} onChange={event => {
            const confirmed = event.currentTarget.form?.elements.namedItem('confirmed')
            if (confirmed instanceof HTMLInputElement) confirmed.checked = false
          }} /></label>
          <label className="cc-check"><input type="checkbox" name="confirmed" defaultChecked={schedule.confirmed_sales_currency} /> Recorded sales use this currency</label>
          <p className="da-panel-note">Confirm only the currency already used in your sales file. Changing the report currency does not convert prices.</p>
          <button className="button" disabled={busy || !can('schedule')}>Save report schedule</button>
        </form>
        <p className="da-panel-note">Weekly schedules run on Monday. Monthly schedules run on the first. Next run (display time): {local(chosen.next_at)}</p>
        <button className="button" disabled={busy || dirty || !can('schedule')} onClick={() => void perform(async () => {
          const run = await api<Run>('/schedules/' + cadence + '/run', { method: 'POST' })
          setNotice('Generation #' + run.id + ' is ' + run.status + '.')
          setFilters(''); setOffset(0); reload(value => value + 1)
        })}>Generate now</button>
        {dirty && <p>Save schedule changes before generating.</p>}
      </> : <EvidenceState kind="loading">Loading schedules…</EvidenceState>}
    </section>
    <section className="panel cc-card workflow-target" id="report-history" aria-label="Report history">
      <h2>Report history</h2>
      <form key={filters} className="cc-filters" onSubmit={event => {
        event.preventDefault()
        const query = new URLSearchParams()
        new FormData(event.currentTarget).forEach((value, key) => { if (value) query.set(key, String(value)) })
        setOffset(0); setFilters(query.toString())
      }}>
        <label>History frequency<select name="cadence" defaultValue={new URLSearchParams(filters).get('cadence') ?? ''}><option value="">All</option>
          {cadences.map(item => <option key={item}>{item}</option>)}</select></label>
        <label>Generation status<select name="status" defaultValue={new URLSearchParams(filters).get('status') ?? ''}><option value="">All</option>
          {[...active, 'succeeded', 'partial', 'failed'].map(item => <option key={item}>{item}</option>)}</select></label>
        <label>History product ID<input name="product" maxLength={4096} defaultValue={new URLSearchParams(filters).get('product') ?? ''} /></label>
        <label>History store ID<input name="store" maxLength={4096} defaultValue={new URLSearchParams(filters).get('store') ?? ''} /></label>
        <button className="button">Apply history filters</button>
      </form>
      {!history ? <EvidenceState kind="loading">Loading report history…</EvidenceState> : history.rows.length === 0 ? <EvidenceState kind="empty">No reports match these filters.</EvidenceState> :
        <TableRegion className="da-table" label="Report history table"><table>
          <thead><tr><th>Run</th><th>Exact scope filters</th><th>Reporting period</th><th>Status</th><th>Snapshot</th></tr></thead>
          <tbody>{history.rows.map(run => <tr key={run.id}>
            <td>#{run.id} · {run.cadence}<small>{run.trigger} · {local(run.queued_at)}</small></td>
            <td>{run.scope.product ?? 'All products'} / {run.scope.store ?? 'All stores'}</td>
            <td>{run.period_start ? run.period_start + ' to ' + run.period_end : '—'}</td>
            <td><StatusTag value={run.status} />{run.error && <small>{run.error}</small>}</td>
            <td>{run.result && <button className="da-text-button" disabled={busy} onClick={() => void perform(async () => {
              setPreview(await api<Snapshot>('/' + run.result?.report_id))
            })}>{run.result.duplicate ? 'Open existing report' : 'Open report'}</button>}</td>
          </tr>)}</tbody>
        </table></TableRegion>}
      {offset > 0 && <button className="button" onClick={() => setOffset(offset - 30)}>Previous</button>}
      {history?.next_offset != null && <button className="button" onClick={() => setOffset(history.next_offset!)}>Next</button>}
    </section>
  </div>
}
