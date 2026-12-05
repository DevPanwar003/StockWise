import { formatTimestamp } from './ui/format'
import { useEffect, useState, type FormEvent } from 'react'
import { useSession } from './SessionGate'
import { useReadOnly } from './capabilities'

type Schedule = { enabled: boolean; interval_minutes: number; product: string | null; store: string | null }
type Run = {
  id: number; trigger: string; status: string; started_at: string | null; queued_at: string; due_at: string
  duration_seconds: number | null; attempts: number; error: string | null
  result: { message: string | null; alerts: { evaluated_series: number; opened: number; resolved: number } | null
    refresh: { status: string; reason?: string; model?: string; origin?: string; horizon?: number } | null } | null
}
type Health = { schedule: Schedule; next_at: string | null; history: Run[] }

const local = (value: string | null) => value ? formatTimestamp(value) : '—'

async function api(path = '', init?: RequestInit) {
  const response = await fetch('/api/monitoring' + path, init)
  const data = await response.json()
  if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : 'Monitoring request failed.')
  return data
}

export default function MonitoringPanel({ onComplete }: { onComplete: () => void }) {
  const readOnly = useReadOnly()
  const canSchedule = useSession().can('schedule')
  const [health, setHealth] = useState<Health | null>(null)
  const [draft, setDraft] = useState<Schedule | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [feedback, setFeedback] = useState('')
  const [poll, setPoll] = useState(0)
  const finished = health?.history.find(run => run.status === 'succeeded' || run.status === 'partial')?.id
  useEffect(() => { if (finished !== undefined) onComplete() }, [finished, onComplete])
  useEffect(() => {
    if (readOnly) return
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout>
    async function load() {
      try {
        const state: Health = await api('', { signal: controller.signal })
        if (controller.signal.aborted) return
        setHealth(state)
        setDraft(draft => draft ?? state.schedule)
        setError('')
      } catch {
        if (!controller.signal.aborted) setError('Monitoring status could not load.')
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(load, 4000)
      }
    }
    void load()
    return () => { controller.abort(); clearTimeout(timer) }
  }, [poll, readOnly])

  async function submit(event?: FormEvent<HTMLFormElement>) {
    event?.preventDefault()
    if (!draft) return
    setBusy(true); setError(''); setFeedback('')
    try {
      if (event) {
        await api('', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(draft) })
        setFeedback('Schedule saved.')
      } else {
        const run: Run = await api('/run', { method: 'POST' })
        setFeedback('Monitoring execution #' + run.id + ' is ' + run.status + '.')
      }
      setPoll(value => value + 1)
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Monitoring request failed.')
    } finally {
      setBusy(false)
    }
  }

  if (readOnly) return null
  const active = health?.history.some(run => ['queued', 'retrying', 'running'].includes(run.status))
  const dirty = health && draft && JSON.stringify(health.schedule) !== JSON.stringify(draft)
  return <section className="panel cc-card" aria-labelledby="monitoring-heading">
    <h2 id="monitoring-heading">Automated monitoring</h2>
    <p>One workspace schedule evaluates up to 20 exact series. For eligible baseline refreshes, enter an exact series.
      Refreshed forecasts are advisory and do not replace saved forecasts.</p>
    {error && <p role="alert">{error}</p>}
    {feedback && <p role="status">{feedback}</p>}
    {(!health || !draft) ? <p>{error ? 'Retrying status checks…' : 'Loading monitoring…'}</p> : <>
      <form className="cc-filters" onSubmit={submit}>
        <label className="cc-check"><input type="checkbox" checked={draft.enabled}
          onChange={e => setDraft({ ...draft, enabled: e.target.checked })} /> Enable schedule</label>
        <label>Interval (minutes)<input type="number" min={1} max={10080} required value={draft.interval_minutes}
          onChange={e => setDraft({ ...draft, interval_minutes: Number(e.target.value) })} /></label>
        <label>Monitoring product ID<input maxLength={4096} value={draft.product ?? ''}
          onChange={e => setDraft({ ...draft, product: e.target.value || null })} /></label>
        <label>Monitoring store ID<input maxLength={4096} value={draft.store ?? ''}
          onChange={e => setDraft({ ...draft, store: e.target.value || null })} /></label>
        <button className="button" disabled={busy || !canSchedule}>Save schedule</button>
        <button type="button" className="button" disabled={busy || active || !!dirty || !canSchedule}
          onClick={() => void submit()}>Run now</button>
      </form>
      <p>Next scheduled run {health.next_at ? local(health.next_at) : '— disabled'}</p>
      {dirty && <p>Save the scope and schedule before running.</p>}
      {health.history.length === 0 ? <p>No executions yet.</p> : <div className="table-scroll da-table" tabIndex={0}><table>
        <caption>Recent monitoring executions</caption>
        <thead><tr><th>Execution</th><th>Display time</th><th>Status</th><th>Duration</th><th>Evidence</th></tr></thead>
        <tbody>{health.history.map(run => <tr key={run.id}>
          <td>#{run.id} · {run.trigger}</td><td>{local(run.started_at ?? run.queued_at)}</td>
          <td>{run.status} · {run.attempts} attempts{run.status === 'retrying' && ' · Retry ' + local(run.due_at)}</td>
          <td>{run.duration_seconds === null ? '—' : run.duration_seconds + ' s'}</td>
          <td>{run.error ?? run.result?.message}
            {run.result?.alerts && <div>{run.result.alerts.evaluated_series} assessed · {run.result.alerts.opened} alerts opened</div>}
            {run.result?.refresh && <div>{run.result.refresh.reason ??
              ('Advisory ' + run.result.refresh.model + ' forecast · ' + run.result.refresh.horizon + ' days · origin ' + run.result.refresh.origin)}</div>}
          </td>
        </tr>)}</tbody>
      </table></div>}
    </>}
  </section>
}
