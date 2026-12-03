import { useRef, useState, type FormEvent } from 'react'

type Scope = { version: number; product: string; store: string | null }
type Status = {
  account: { enabled: boolean; opening_units: number; journal_units: number; verified_through: string | null } | null
  active_snapshot: { id: string; date: string; source: string } | null
  movements: { id: string; kind: string; effective_date: string; quantity_delta: number; source_reference: string | null }[]
  reconciliations: { counted_units: number; verified_through: string; evidence_reference: string; recorded_at: string }[]
}
const today = () => new Date().toISOString().slice(0, 10)
const data = (event: FormEvent<HTMLFormElement>) => Object.fromEntries(new FormData(event.currentTarget))

async function request<T>(path: string, body?: object): Promise<T> {
  const response = await fetch('/api/inventory-ledger' + path, {
    method: body ? 'POST' : 'GET', headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  })
  const value = await response.json()
  if (!response.ok) throw Error(typeof value.detail === 'string' ? value.detail : value.detail?.[0]?.msg ?? 'Ledger request failed.')
  return value as T
}

export function LedgerReconciliation({ version }: { version: number }) {
  const [scope, setScope] = useState<Scope | null>(null)
  const [report, setReport] = useState<Status | null>(null)
  const [kind, setKind] = useState('sale')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const retry = useRef<{ key: string; id: string } | null>(null)

  async function read(next: Scope) {
    const query = new URLSearchParams({ version: String(next.version), product: next.product })
    if (next.store !== null) query.set('store', next.store)
    setReport(await request<Status>('?' + query))
  }

  async function inspect(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const values = data(event)
    const next = { version, product: String(values.product), store: String(values.store) || null }
    setBusy(true); setError(''); setReport(null); setScope(null)
    try { await read(next); setScope(next) }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not load ledger evidence.') }
    finally { setBusy(false) }
  }

  async function write(event: FormEvent<HTMLFormElement>, path: string) {
    event.preventDefault()
    if (!scope) return
    const values = data(event)
    const form = event.currentTarget
    setBusy(true); setError('')
    const fields = path === '/open' ? { snapshot_id: report?.active_snapshot?.id, cutoff_at: values.cutoff + 'T00:00:00Z' } :
      path === '/movements' ? { kind, source_reference: values.reference, effective_date: values.date,
        quantity_delta: Number(values.delta), reverses_id: values.reversal || null } :
        { verified_through: values.through, counted_units: Number(values.count), evidence_reference: values.evidence,
          complete_external_movements: !!values.complete, confirm: !!values.confirm }
    try {
      const body = { ...scope, ...fields }
      const key = JSON.stringify(body)
      if (path === '/reconcile' && retry.current?.key !== key) retry.current = { key, id: crypto.randomUUID() }
      await request(path, path === '/reconcile' ? { ...body, request_id: retry.current?.id } : body)
      await read(scope)
      form.reset()
      if (path === '/movements') setKind('sale')
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Ledger write failed.') }
    finally { setBusy(false) }
  }

  return <details className="da-table-details">
    <summary>Inventory Ledger Reconciliation</summary>
    <p className="da-panel-note">Stage from an observed closing snapshot dated one day before cutoff. Certify complete external movements and a matching physical count to confirm ledger authority.</p>
    <form className="ins-class-controls" onSubmit={inspect}>
      <label>Ledger product ID<input required maxLength={4096} name="product" disabled={busy} /></label>
      <label>Ledger store ID<input maxLength={4096} name="store" disabled={busy} placeholder="Blank for storeless" /></label>
      <button type="submit" className="button" disabled={busy}>Inspect stock ledger</button>
    </form>
    {error && <p className="da-panel-note" role="alert">{error}</p>}
    {report && <>
      <p className="da-panel-note">{scope?.product}{scope?.store && ' · ' + scope.store}</p>
      {!report.account ? <form className="ins-class-controls" onSubmit={event => void write(event, '/open')}>
        <label>Ledger cutoff UTC date<input name="cutoff" type="date" required max={today()} defaultValue={today()} /></label>
        <button type="submit" className="button" disabled={busy || !report.active_snapshot || report.active_snapshot.source === 'simulated'}>Stage ledger opening</button>
        <p className="da-panel-note">Active snapshot {report.active_snapshot?.date ?? 'unavailable'} · {report.active_snapshot?.source ?? 'no count'}</p>
      </form> : <>
        <p className="da-panel-note" role="status">{report.account.enabled ? 'Ledger authority enabled' : 'Opening staged · snapshot authority'}
          {' '}· Opening {report.account.opening_units} · Journal {report.account.journal_units} · Verified through {report.account.verified_through ?? 'unavailable'}</p>
        <form className="ins-class-controls" onSubmit={event => void write(event, '/movements')}>
          <label>Movement type<select value={kind} onChange={e => setKind(e.target.value)}>
            <option value="sale">Sale</option><option value="return">Return</option><option value="adjustment">Adjustment</option><option value="correction">Reverse external movement</option>
          </select></label>
          <label>Movement date<input name="date" required type="date" max={today()} defaultValue={today()} /></label>
          <label>Signed units<input name="delta" required type="number" min={-1000000} max={1000000} step={1} /></label>
          <label>Movement evidence reference<input name="reference" required maxLength={240} /></label>
          {kind === 'correction' && <label>Original movement ID<input name="reversal" required /></label>}
          <button type="submit" className="button" disabled={busy}>Post external movement</button>
        </form>
        <form className="ins-class-controls" onSubmit={event => void write(event, '/reconcile')}>
          <label>Verified through UTC date<input name="through" required type="date" max={today()} defaultValue={today()} /></label>
          <label>Physical count<input name="count" required type="number" min={0} max={Number.MAX_SAFE_INTEGER} step={1} /></label>
          <label>Reconciliation evidence reference<input name="evidence" required maxLength={240} /></label>
          <label><span><input name="complete" required className="ins-finance-check" type="checkbox" /> External movements are complete</span></label>
          <label><span><input name="confirm" required className="ins-finance-check" type="checkbox" /> Confirm ledger authority for this exact item</span></label>
          <button type="submit" className="button" disabled={busy}>Reconcile and confirm</button>
        </form>
      </>}
      <details><summary>Recent movement and verification evidence</summary>
        <ul>{report.movements.map(row => <li key={row.id}>{row.effective_date} · {row.kind} · {row.quantity_delta} ·
          {' '}{row.source_reference ?? 'Goods receipt'} · <code>{row.id}</code></li>)}</ul>
        <ul>{report.reconciliations.map(row => <li key={row.recorded_at}>{row.verified_through} · {row.counted_units} · {row.evidence_reference}</li>)}</ul>
      </details>
    </>}
  </details>
}
