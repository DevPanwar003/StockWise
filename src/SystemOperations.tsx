import { useEffect, useState } from 'react'
import { formatTimestamp, formatValue } from './ui/format'

type Job = { id: number; job: string; status: string; attempts: number; duration_seconds: number | null; due_at: string; lease_expired: boolean; stalled: boolean }
type Health = {
  checked_at: string
  database: string
  datasets: { versions: number; bytes: number }
  limits: { dataset_versions: number; dataset_bytes: number; tenant_per_minute: number; concurrent_writes: number }
  storage: { state: string; free_bytes?: number; total_bytes?: number }
  backup: { state: string; latest_verified_at?: string }
  recovery_allowed: boolean
  jobs: Job[]
}

const endpoint = '/api/system-operations'
const mib = (bytes: number | undefined) => bytes === undefined ? 'Unavailable' : formatValue(bytes / 1024 ** 2) + ' MiB'

export function SystemOperations() {
  const [health, setHealth] = useState<Health | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [released, setReleased] = useState(false)
  const [pending, setPending] = useState<number | null>(null)

  async function refresh(signal?: AbortSignal) {
    setLoading(true)
    try {
      const response = await fetch(endpoint, { signal })
      if (response.status === 403) { setHealth(null); setError(''); return }
      if (!response.ok) throw new Error()
      setHealth(await response.json())
      setError('')
    } catch {
      if (!signal?.aborted) setError('System health is unavailable. Check the deployment readiness probe.')
    } finally {
      if (!signal?.aborted) setLoading(false)
    }
  }

  useEffect(() => {
    const controller = new AbortController()
    void refresh(controller.signal)
    return () => controller.abort()
  }, [])

  async function release(job: Job) {
    setPending(job.id); setReleased(false); setError('')
    try {
      const response = await fetch(endpoint + '/jobs/' + job.id + '/release', { method: 'POST' })
      if (!response.ok) {
        const body = await response.json()
        await refresh()
        setError(typeof body.detail === 'string' ? body.detail : 'The lease could not be released.')
        return
      }
      setReleased(true)
      await refresh()
    } catch {
      setError('The lease could not be released. Refresh before retrying.')
    } finally { setPending(null) }
  }

  if (!health && !error) return null
  return <section className="panel settings-panel" aria-labelledby="system-operations">
    <h2 id="system-operations">System operations</h2>
    <button type="button" className="button" disabled={loading || pending !== null} onClick={() => void refresh()}>Refresh health</button>
    {error && <p role="alert">{error}</p>}
    {released && <p role="status">Expired lease released. The scheduler controls retries.</p>}
    {health && <>
      <p>Checked {formatTimestamp(health.checked_at)} · Database {health.database}</p>
      <dl className="settings-details">
        <div><dt>Dataset versions</dt><dd>{health.datasets.versions} of {health.limits.dataset_versions}</dd></div>
        <div><dt>Original CSV storage</dt><dd>{mib(health.datasets.bytes)} of {mib(health.limits.dataset_bytes)}</dd></div>
        <div><dt>Storage volume</dt><dd>{mib(health.storage.free_bytes)} free · {health.storage.state}</dd></div>
        <div><dt>Process limits</dt><dd>{health.limits.tenant_per_minute} requests/minute · {health.limits.concurrent_writes} concurrent writes</dd></div>
        <div><dt>Backup evidence</dt><dd>{health.backup.state.replace('_', ' ')}{health.backup.latest_verified_at && ' · ' + formatTimestamp(health.backup.latest_verified_at)}</dd></div>
      </dl>
      {health.jobs.length ? <ul className="workflow-timeline">{health.jobs.map(job => <li key={job.id}>
        <strong>{job.job} #{job.id}</strong> · {job.status} · {job.attempts} attempts{job.duration_seconds !== null && ' · ' + job.duration_seconds + ' s'}
        {job.stalled && <p>Work is overdue. Check the worker before restarting it.</p>}
        {job.lease_expired && <p>Execution lease expired. {health.recovery_allowed && <button type="button" className="button"
          disabled={pending !== null || loading} onClick={() => void release(job)}>Release expired lease for job {job.id}</button>}</p>}
      </li>)}</ul> : <p>No recent monitoring or report executions.</p>}
    </>}
  </section>
}
