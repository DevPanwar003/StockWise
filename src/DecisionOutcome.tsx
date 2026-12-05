import { useSession } from './SessionGate'
import { formatTimestamp } from './ui/format'
import { useEffect, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'

type Outcome = {
  outcome: 'unverified' | 'approved' | 'executed' | 'observed'; decision_status: string; kind: string; version: number
  product: string; store: string | null; projected_impact: { value: number; unit: string } | null
  evidence: { order_number: string; order_status: string; issuance_id: string; unit: string | null; currency: string;
    committed_units: number; net_received_units: number | null; unreceived_units: number | null; committed_cost: string;
    invoice_evidence: { net_units: number; net_purchase_cost: string } | null; agreed_cost_for_invoiced_units: string | null;
    net_invoice_variance: string | null; issued_at: string; linked_at: string; reason: string } | null
}

export default function DecisionOutcome({ id, onLink }: { id: string; onLink: () => void }) {
  const canExecute = useSession().can('execute')
  const [data, setData] = useState<Outcome | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const endpoint = '/api/operations/outcomes/' + id

  async function load(init?: RequestInit) {
    const response = await fetch(endpoint, init)
    const result = await response.json()
    if (!response.ok) throw Error(typeof result.detail === 'string' ? result.detail : 'Outcome evidence could not load.')
    return result as Outcome
  }

  useEffect(() => {
    const controller = new AbortController()
    setData(null); setError('')
    void load({ signal: controller.signal }).then(result => {
      if (!controller.signal.aborted) setData(result)
    }).catch(cause => { if (!controller.signal.aborted) setError(cause.message) })
    return () => controller.abort()
  }, [endpoint])

  function link(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    setBusy(true); setError('')
    void load({ method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ order_number: form.get('order'), reason: form.get('reason') }) })
      .then(result => { setData(result); onLink() }).catch(cause => setError(cause.message)).finally(() => setBusy(false))
  }

  const evidence = data?.evidence
  return <section className="panel cc-card" aria-label="Decision outcome">
    <h2>Decision outcome</h2>
    {error && <p role="alert">{error}</p>}
    {!data ? (error ? null : <p role="status">Loading outcome evidence…</p>) : <>
      <p>Decision {data.decision_status} · Outcome {data.outcome} · {data.product} / {data.store ?? 'Storeless'} · Dataset v{data.version}</p>
      {data.projected_impact && <p>Original proposal evidence: {data.projected_impact.value} {data.projected_impact.unit}.</p>}
      {evidence ? <>
        <p>Issued order {evidence.order_number} ({evidence.order_status}) · {formatTimestamp(evidence.issued_at)}</p>
        <p>Issued commitment {evidence.committed_units} {evidence.unit} · Net posted receipts {evidence.net_received_units ?? 'Unavailable'} · Unreceived {evidence.unreceived_units ?? 'Unavailable'}</p>
        <p>Agreed commitment {evidence.committed_cost} {evidence.currency} · Net invoiced purchase cost {evidence.invoice_evidence?.net_purchase_cost ?? 'Unavailable'} {evidence.currency}</p>
        <p>Agreed cost for the same {evidence.invoice_evidence?.net_units ?? '—'} invoiced units: {evidence.agreed_cost_for_invoiced_units ?? 'Unavailable'}
          {' · Net invoice variance before tax: '}{evidence.net_invoice_variance ?? 'Unavailable'}</p>
        <p>{evidence.reason} · Linked {formatTimestamp(evidence.linked_at)} · Issuance {evidence.issuance_id}</p>
        <p>Receipts measure fulfilment and are not evidence of avoided stockouts or realized savings.</p>
        <Link to="/replenishment">Open purchasing workspace</Link>
      </> : <p>No verified execution is linked.</p>}
      {canExecute && !evidence && data.outcome === 'approved' && data.kind === 'purchase' && <form className="cc-filters" onSubmit={link}>
        <label>Issued order number<input name="order" required maxLength={120} /></label>
        <label>Evidence link reason<input name="reason" required maxLength={500} /></label>
        <button className="button" disabled={busy}>Link issued order</button>
      </form>}
    </>}
  </section>
}
