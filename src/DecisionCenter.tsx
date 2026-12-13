import { usePlanningContext } from './ui/planningContext'
import { PlanningContextNote } from './ui/PlanningContextNote'
import { formatTimestamp, units } from './ui/format'
import { StatusTag, WorkflowNav } from './ui/Workflow'
import { TableRegion } from './ui/TableRegion'
import { useEffect, useState, type FormEvent } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useSession } from './SessionGate'
import { useReadOnly } from './capabilities'
import './demand-analytics/demand.css'
import './command-center.css'

const kinds = { purchase: 'Purchase', transfer: 'Inter-store transfer', supplier: 'Supplier review',
  excess_stock: 'Excess stock', model_review: 'Model review' } as const
type Kind = keyof typeof kinds
type Scope = { kind: Kind; product: string; store: string | null; destination_store: string | null }
type Evidence = { scope: Scope; version: number; action: string; module: string; assumptions: string[]
  impact: { value: number; unit: string; estimated: boolean } | null
  criteria: { signal: string; finding: Record<string, unknown>; alerts: { id: string }[] }
  recommendation: { why: string; warnings: string[] } | null }
type Preview = { revision: string; evidence: Evidence; monitoring_run: number | null }
type Decision = Evidence & { id: string; status: string; revision: string; expires_at: string; monitoring_run: number | null
  history?: { status: string; timestamp: string; reason: string }[] }

async function request<T>(path: string, body?: object, signal?: AbortSignal): Promise<T> {
  const response = await fetch('/api/decisions' + path, { signal, ...(body ? {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  } : {}) })
  const data = await response.json()
  if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : data.detail?.[0]?.msg ?? 'Decision request failed.')
  return data
}

const kindOptions = Object.entries(kinds).map(([value, label]) => <option key={value} value={value}>{label}</option>)
const statuses = ['pending', 'approved', 'rejected', 'expired', 'superseded']
const date = (value: string) => formatTimestamp(value)

function EvidenceDetails({ data, revision, monitoring }: { data: Evidence; revision: string; monitoring: number | null }) {
  return <div>
    <h3>{data.action}</h3>
    <p>Dataset v{data.version} · {data.scope.product} · {data.scope.store ?? 'Storeless'}
      {data.scope.destination_store && ' → ' + data.scope.destination_store}</p>
    <p>{data.impact ? (data.impact.estimated ? 'Estimated ' : 'Observed ') + units(data.impact.value) + ' ' + data.impact.unit : 'Impact unavailable'}</p>
    <p>{data.recommendation?.why}</p>
    <ul>{[...data.assumptions, ...(data.recommendation?.warnings ?? [])].map(item => <li key={item}>{item}</li>)}</ul>
    {monitoring !== null && <p>Related monitoring execution #{monitoring}</p>}
    <details><summary>Evidence details and revision</summary>
      <p>{data.criteria.signal.replaceAll('_', ' ')}</p>
      <p style={{ overflowWrap: 'anywhere' }}>{revision}</p>
      <dl>{Object.entries(data.criteria.finding).filter(([, value]) => value !== null).map(([key, value]) =>
        <div key={key}><dt>{key.replaceAll('_', ' ')}</dt><dd>{typeof value === 'object' ? JSON.stringify(value) : String(value)}</dd></div>)}</dl>
      {data.criteria.alerts.length > 0 && <Link to="/alerts">Review related alerts</Link>}
    </details>
    <Link to={'/' + data.module}>Open supporting workspace</Link>
  </div>
}


export default function DecisionCenter() {
  const linked = usePlanningContext()
  const readOnly = useReadOnly()
  const { can } = useSession()
  const [params] = useSearchParams()
  const initialKind = params.get('kind') as Kind | null
  const [kind, setKind] = useState<Kind>(initialKind && Object.prototype.hasOwnProperty.call(kinds, initialKind) ? initialKind : 'purchase')
  const [proposal, setProposal] = useState<Preview | null>(null)
  const [filters, setFilters] = useState('')
  const [offset, setOffset] = useState(0)
  const [nextOffset, setNextOffset] = useState<number | null>(null)
  const [rows, setRows] = useState<Decision[]>([])
  const [selected, setSelected] = useState<Decision | null>(null)
  const [revision, reload] = useState(0)
  const [waiting, setWaiting] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  useEffect(() => {
    if (readOnly) return
    const controller = new AbortController()
    setLoading(true)
    request<{ rows: Decision[]; next_offset: number | null }>('?' + filters + '&offset=' + offset, undefined, controller.signal)
      .then(result => { if (!controller.signal.aborted) { setRows(result.rows); setNextOffset(result.next_offset) } })
      .catch(cause => { if (!controller.signal.aborted) setError(cause.message) })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [readOnly, filters, offset, revision])

  async function perform(action: () => Promise<void>) {
    setWaiting(true); setError(''); setNotice('')
    try { await action() } catch (cause) { setError(cause instanceof Error ? cause.message : 'Decision request failed.') }
    finally { setWaiting(false) }
  }

  function preview(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    setProposal(null)
    void perform(async () => setProposal(await request<Preview>(linked.scope ? '/preview?version=' + linked.scope.version : '/preview', {
      kind, product: data.get('product'), store: data.get('store') || null,
      destination_store: kind === 'transfer' ? data.get('destination') || null : null,
    })))
  }

  async function show(id: string) {
    setSelected(await request<Decision>('/' + id))
  }

  function review(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!selected) return
    const reason = new FormData(event.currentTarget).get('reason')
    const status = (event.nativeEvent as SubmitEvent).submitter?.getAttribute('value')
    if (status !== 'approved' && status !== 'rejected') return
    const id = selected.id
    void perform(async () => {
      try {
        await request('/' + id + '/review', { status, reason, revision: selected.revision, request_key: crypto.randomUUID() })
        setNotice('Decision ' + status + '.')
      } finally {
        reload(value => value + 1)
        await show(id)
      }
    })
  }
  if (readOnly) return <section className="panel cc-card"><h1>Decision Center</h1><p>Available in a writable workspace.</p></section>
  return <div className="demand-analytics command-center">
    <header className="overview-head da-heading"><div><h1>Decision Center</h1>
      <p>Approval records intent only.</p></div></header>
    {error && <p role="alert">{error} <button className="da-text-button" onClick={() => { setError(''); reload(value => value + 1) }}>Refresh</button></p>}
    {notice && <p role="status">{notice}</p>}
    <WorkflowNav sections={[
      ...(can('plan') ? [['decision-proposal', 'New proposal']] as const : []), ['decision-inbox', 'Inbox'],
      ...(selected ? [['decision-details', 'Selected decision']] as const : []),
    ]} />
    {can('plan') && <section className="panel cc-card workflow-target" id="decision-proposal" aria-label="New proposal">
      <h2>New proposal</h2>
      <PlanningContextNote scope={linked.scope} warning={linked.warning} />
      <form key={linked.scope ? JSON.stringify(linked.scope) : 'manual'} className="cc-filters" onSubmit={preview} onChange={() => setProposal(null)}>
        <label>Proposal type<select value={kind} onChange={event => setKind(event.target.value as Kind)}>{kindOptions}</select></label>
        <label>Proposal product ID<input name="product" required maxLength={4096} defaultValue={linked.scope?.product ?? (params.has('dataset') ? '' : params.get('product') ?? '')} /></label>
        <label>Proposal store ID<input name="store" required={kind === 'transfer'} maxLength={4096} defaultValue={linked.scope?.store ?? (params.has('dataset') ? '' : params.get('store') ?? '')} /></label>
        {kind === 'transfer' && <label>Destination store ID<input name="destination" required maxLength={4096} /></label>}
        <button className="button" disabled={waiting || linked.checking}>Preview evidence</button>
      </form>
      <p>Enter exact identifiers. Leave store blank for a storeless series.</p>
      {proposal && <>
        <EvidenceDetails data={proposal.evidence} revision={proposal.revision} monitoring={proposal.monitoring_run} />
        <button className="button" disabled={waiting} onClick={() => void perform(async () => {
          const decision = await request<Decision>('', { scope: proposal.evidence.scope, revision: proposal.revision, request_key: crypto.randomUUID() })
          setProposal(null); reload(value => value + 1); await show(decision.id); setNotice('Proposal submitted.')
        })}>Submit proposal</button>
      </>}
    </section>}
    <section className="panel cc-card workflow-target" id="decision-inbox" aria-label="Decision inbox">
      <h2>Decision inbox</h2>
      <form className="cc-filters" onSubmit={event => {
        event.preventDefault()
        const query = new URLSearchParams()
        new FormData(event.currentTarget).forEach((value, key) => { if (value) query.set(key, String(value)) })
        setOffset(0); setFilters(query.toString()); setSelected(null)
      }}>
        <label>Decision state<select name="status"><option value="">All states</option>{statuses.map(status => <option key={status}>{status}</option>)}</select></label>
        <label>Decision type<select name="kind"><option value="">All types</option>{kindOptions}</select></label>
        <label>Filter product ID<input name="product" maxLength={4096} /></label>
        <label>Filter store ID<input name="store" maxLength={4096} /></label>
        <button className="button" disabled={loading}>Apply decision filters</button>
      </form>
      {loading ? <p role="status">Loading decisions…</p> : rows.length === 0 ? <p>No decisions match these filters.</p> :
        <TableRegion className="da-table" label="Decision inbox table"><table>
          <thead><tr><th>Proposal</th><th>Product</th><th>Store</th><th>State</th></tr></thead>
          <tbody>{rows.map(row => <tr key={row.id}>
            <td><button className="da-text-button" disabled={waiting} onClick={() => void perform(() => show(row.id))}>{kinds[row.scope.kind]}</button></td>
            <td>{row.scope.product}</td><td>{row.scope.store ?? 'Storeless'}</td><td><StatusTag value={row.status} /></td>
          </tr>)}</tbody>
        </table></TableRegion>}
      {offset > 0 && <button className="button" onClick={() => setOffset(offset - 50)}>Previous</button>}
      {nextOffset !== null && <button className="button" onClick={() => setOffset(nextOffset)}>Next</button>}
    </section>
    {selected && <section className="panel cc-card workflow-target" id="decision-details" aria-label="Decision details">
      <h2>Decision details</h2>
      <p><StatusTag value={selected.status} /> · Review deadline {date(selected.expires_at)}</p>
      <EvidenceDetails data={selected} revision={selected.revision} monitoring={selected.monitoring_run} />
      {selected.status === 'pending' && can('approve') && <form className="cc-filters" key={selected.id} onSubmit={review}>
        <label>Decision reason<input name="reason" required maxLength={500} /></label>
        <button className="button" value="approved" disabled={waiting}>Approve intent</button>
        <button className="button" value="rejected" disabled={waiting}>Reject proposal</button>
      </form>}
      <p><Link to={'/operations?decision=' + selected.id}>Review operational outcome</Link></p>
      <h3>Decision history</h3>
      <ol className="workflow-timeline">{selected.history?.map((event, index) => <li key={index}>{event.status} · {date(event.timestamp)} · {event.reason}</li>)}</ol>
    </section>}
  </div>
}
