import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { formatTimestamp } from '../ui/format'
import { useSession } from '../SessionGate'
import type { Dataset } from './api'

type Kind = 'products' | 'suppliers' | 'sales'
type Review = { revision: string; rows: number; unchanged: number; new_or_completed: number; error_count: number
  issues: { record: number; message: string }[]; samples: { record: number; values: Record<string, string> }[] }
type Receipt = { id: string; kind: string; dataset_version: number; created_at: string; rows: number; unchanged: number }

async function request<T>(path: string, body?: object): Promise<T> {
  const response = await fetch(path, body ? { method: 'POST', body: JSON.stringify(body),
    headers: { 'Content-Type': 'application/json' } } : undefined)
  const data = await response.json()
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : data.detail?.[0]?.msg ?? 'Import request failed.')
  return data as T
}

export function IntegrationWorkspace({ version, onSalesDraft }: { version: number; onSalesDraft: (draft: Dataset) => void }) {
  const { can } = useSession()
  const bulk = can('procure')
  const [kind, setKind] = useState<Kind>('sales')
  const [file, setFile] = useState<{ csv: string; name: string }>()
  const [review, setReview] = useState<Review>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [history, setHistory] = useState<Receipt[]>([])
  const [next, setNext] = useState<number | null>(null)

  async function loadHistory(offset = 0) {
    try {
      const result = await request<{ rows: Receipt[]; next_offset: number | null }>('/api/integrations/history?offset=' + offset)
      setHistory(items => offset ? [...items, ...result.rows] : result.rows)
      setNext(result.next_offset)
    } catch {
      setError('Import history is unavailable. Refresh and try again.')
    }
  }

  useEffect(() => { if (bulk) void loadHistory() }, [bulk])

  async function run(task: () => Promise<void>) {
    setBusy(true); setMessage(''); setError('')
    try { await task() }
    catch (failure) { setError(failure instanceof Error ? failure.message : 'Retry the import.') }
    finally { setBusy(false) }
  }

  return <section className="panel dc-history workflow-target" id="business-imports" aria-labelledby="business-import-heading">
    <div className="dc-section-title"><h2 id="business-import-heading">Business imports</h2>
      <p>Stage daily sales increments or review product and supplier worksheets for active sales version {version}.</p></div>
    <Link className="workflow-link" to="/settings">Open setup and CSV templates</Link>
    <label>Import type<select value={kind} disabled={busy} onChange={event => {
      setKind(event.target.value as Kind); setFile(undefined); setReview(undefined); setMessage(''); setError('')
    }}>
      <option value="sales">Incremental daily sales</option>
      {bulk && <><option value="products">Product mappings</option><option value="suppliers">Supplier terms</option></>}
    </select></label>
    <p>{kind === 'sales' ? 'Use the active CSV columns with one record per date, product and store. Exact repetitions are skipped. Conflicts stop the import.'
      : 'Use the worksheet template and exact IDs. A conflicting row blocks the complete batch.'}</p>
    <label>Business import CSV<input key={kind} type="file" accept=".csv" disabled={busy} onChange={event => {
      const selected = event.currentTarget.files?.[0]
      event.currentTarget.value = ''
      setFile(undefined); setReview(undefined)
      if (!selected) return
      void run(async () => {
        if (!/\.csv$/i.test(selected.name) || selected.size > 400_000) throw new Error('Choose a .csv file up to 400 KB.')
        const csv = new TextDecoder('utf-8', { fatal: true }).decode(await selected.arrayBuffer())
        setFile({ csv, name: selected.name })
      })
    }} /></label>
    {file && <p>{file.name}</p>}
    {error && <p role="alert">{error}</p>}
    {message && <p role="status">{message}</p>}
    {file && <button className="button" type="button" disabled={busy} onClick={() => void run(async () => {
      if (kind === 'sales') {
        const result = await request<Dataset>('/api/datasets/incremental', { version, ...file })
        onSalesDraft(result)
        setMessage(result.reused ? 'Existing sales version reopened. Active sales have not changed.' : 'Increment staged. Validate and confirm the new sales version.')
      } else {
        setReview(await request<Review>('/api/integrations/preview', { version, kind, csv: file.csv }))
      }
    })}>{kind === 'sales' ? 'Stage sales increment' : 'Preview worksheet'}</button>}
    {review && <>
      <p role="status">{review.rows} rows · {review.new_or_completed} valid changes · {review.unchanged} unchanged · {review.error_count} errors</p>
      {review.samples.length > 0 && <div className="table-scroll dc-table" tabIndex={0} role="region" aria-label="Reviewed worksheet records">
        <table><thead><tr><th scope="col">Record</th>{Object.keys(review.samples[0].values).map(column =>
          <th scope="col" key={column}>{column}</th>)}</tr></thead>
          <tbody>{review.samples.map(row => <tr key={row.record}><th scope="row">{row.record}</th>{Object.entries(row.values).map(([key, value]) =>
            <td key={key}>{value || '—'}</td>)}</tr>)}</tbody></table>
      </div>}
      {review.issues.length > 0 && <ul>{review.issues.map(issue => <li key={issue.record}>Record {issue.record} · {issue.message}</li>)}</ul>}
      {review.error_count > review.issues.length && <p>The first 100 errors are shown. Correct the file and preview again.</p>}
      <button type="button" className="button" disabled={busy || Boolean(review.error_count)} onClick={() => void run(async () => {
        if (!file) return
        const result = await request<{ replayed: boolean }>('/api/integrations/apply', { version, kind, csv: file.csv, revision: review.revision, confirmed: true })
        setReview(undefined)
        setMessage(result.replayed ? 'This worksheet was already applied.' : 'Reviewed worksheet applied.')
        await loadHistory()
      })}>Confirm and apply worksheet</button>
    </>}
    {bulk && <>
      <h3>Applied worksheets</h3>
      {history.length ? <ul>{history.map(row => <li key={row.id}>{row.kind} · v{row.dataset_version} · {row.rows} rows · {row.unchanged} unchanged · {formatTimestamp(row.created_at)}</li>)}</ul>
        : <p>No worksheet imports recorded.</p>}
      {next !== null && <button type="button" className="button" onClick={() => void loadHistory(next)}>Show older imports</button>}
    </>}
  </section>
}
