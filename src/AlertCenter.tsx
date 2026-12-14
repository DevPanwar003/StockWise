import { planningLink } from './ui/planningContext'
import { useSession } from './SessionGate'
import { formatTimestamp } from './ui/format'
import { StatusTag, WorkflowNav } from './ui/Workflow'
import { useEffect, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { useReadOnly } from './capabilities'
import { units } from './demand-analytics/api'
import './demand-analytics/demand.css'
import './command-center.css'

type Alert = { id: string; dataset_version: number; product: string; store: string | null; category: string;
  severity: string; status: string; occurrence: number; opened_at: string; last_seen: string; action: string; module: string;
  evidence: { stock_date: string | null; forecast_origin: string | null; assessment_date: string;
    impact: { value: number; unit: string; estimated: boolean } | null } }
type Page = { rows: Alert[]; next_offset: number | null }
type Detail = Alert & { history: { prior: string | null; state: string; actor: string; reason: string; timestamp: string }[] }
const categories = ['stockout', 'excess', 'dead_stock', 'supplier_delay', 'demand_drift',
  'forecast_deterioration', 'stale_evidence', 'purchasing_risk']
const severities = ['critical', 'high', 'medium', 'low']
const states = ['open', 'acknowledged', 'resolved', 'dismissed']
const human = (value: string) => value.replaceAll('_', ' ')
async function request<T>(path: string, body?: object, signal?: AbortSignal): Promise<T> {
  const response = await fetch('/api/alerts' + path, { method: body ? 'POST' : 'GET', signal,
    body: body ? JSON.stringify(body) : undefined, headers: body ? { 'Content-Type': 'application/json' } : undefined })
  const data = await response.json()
  if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : data.detail?.[0]?.msg ?? 'Alert request failed.')
  return data
}

const decisionKinds: Record<string, string> = { stockout: 'purchase', excess: 'excess_stock', dead_stock: 'excess_stock',
  supplier_delay: 'supplier', demand_drift: 'model_review', forecast_deterioration: 'model_review' }

const ownerImpact: Record<string, string> = {
  stockout: 'Available stock may run out before customers finish buying.',
  excess: 'Stock may last longer than expected and tie up cash.',
  dead_stock: 'This item has shown little or no recorded demand. Check stock and sales coverage before deciding what to do.',
  supplier_delay: 'An expected delivery is late and may leave less stock available to sell.',
  demand_drift: 'Recent sales differ from the earlier pattern. Orders based on the old pattern may be too large or too small.',
  forecast_deterioration: 'Recent forecasts have been less accurate. Review them before using them to order.',
  stale_evidence: 'Sales, stock or forecast information may be too old for a confident decision.',
  purchasing_risk: 'An open purchase or a gap in its evidence may affect how much stock arrives.',
}
const ownerUrgency: Record<string, string> = {
  critical: 'Check now', high: 'Review promptly', medium: 'Review soon', low: 'Keep an eye on it',
}

export default function AlertCenter() {
  const readOnly = useReadOnly()
  const { can, demo, tenant } = useSession()
  const canOperate = can('operate')
  const workspace = demo ? 'demo' : tenant
  const [filters, setFilters] = useState({ severity: '', status: '', category: '', product: '', store: '' })
  const [query, setQuery] = useState(new URLSearchParams())
  const [page, setPage] = useState<Page | null>(null)
  const [offset, setOffset] = useState(0)
  const [revision, setRevision] = useState(0)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [selected, setSelected] = useState<string | null>(null)
  const [detail, setDetail] = useState<Detail | null>(null)

  useEffect(() => {
    if (readOnly) return
    const controller = new AbortController()
    const params = new URLSearchParams(query)
    params.set('offset', String(offset))
    setLoading(true); setPage(null); setError('')
    void request<Page>('?' + params, undefined, controller.signal).then(value => {
      if (!controller.signal.aborted) setPage(value)
    }).catch((cause: Error) => {
      if (!controller.signal.aborted) setError(cause.message)
    }).finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [query, offset, revision, readOnly])

  useEffect(() => {
    setDetail(null)
    if (!selected || readOnly) return
    const controller = new AbortController()
    void request<Detail>('/' + selected, undefined, controller.signal).then(value => {
      if (!controller.signal.aborted) setDetail(value)
    }).catch((cause: Error) => { if (!controller.signal.aborted) setError(cause.message) })
    return () => controller.abort()
  }, [selected, revision, readOnly])

  async function run(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    setBusy(true); setNotice(''); setError('')
    try {
      const rules = Object.fromEntries(['critical_stockout_days', 'high_unmet_units', 'high_delay_days', 'stale_days']
        .map(field => [field, Number(form.get(field))]))
      const result = await request<{ evaluated_series: number; opened: number; resolved: number }>('/evaluate',
        { product: filters.product || null, store: filters.store || null, rules })
      setNotice(`Evaluated ${result.evaluated_series} series · ${result.opened} opened · ${result.resolved} resolved.`)
      setOffset(0); setRevision(value => value + 1)
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Evaluation failed.') }
    finally { setBusy(false) }
  }

  async function transition(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!selected) return
    const form = new FormData(event.currentTarget)
    setBusy(true); setError('')
    try {
      await request('/' + selected + '/transition', { status: form.get('status'), reason: form.get('reason') })
      setRevision(value => value + 1)
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Transition failed.') }
    finally { setBusy(false) }
  }

  return <div className="demand-analytics command-center">
    <div className="overview-head da-heading"><div><h1>Alert Center</h1><p>Review exceptions and their evidence history.</p></div></div>
    {readOnly ? <p className="panel cc-card">The alert inbox is unavailable in the public demo.</p> : <>
      <form className="panel cc-card cc-filters" onSubmit={e => {
        e.preventDefault(); setOffset(0); setSelected(null)
        setQuery(new URLSearchParams(Object.entries(filters).filter(([, value]) => value)))
      }}>
        <label>Exact product ID<input value={filters.product} onChange={e => setFilters({ ...filters, product: e.target.value })} /></label>
        <label>Exact store ID<input value={filters.store} onChange={e => setFilters({ ...filters, store: e.target.value })} /></label>
        {([['severity', severities], ['status', states], ['category', categories]] as const).map(([field, options]) =>
          <label key={field} className="alert-label">{field}<select value={filters[field]}
            onChange={e => setFilters({ ...filters, [field]: e.target.value })}><option value="">All</option>
            {options.map(value => <option key={value} value={value}>{human(value)}</option>)}</select></label>)}
        <button className="button" type="submit">Apply alert filters</button>
      </form>
      <form className="panel cc-card" onSubmit={run}>
        <h2>Run an evaluation</h2><p>Uses the exact product and store entered above. Open alerts stay open when evidence is unavailable.</p>
        <div className="cc-filters">
          {([['critical_stockout_days', 'Critical stockout within days', 2, 30],
            ['high_unmet_units', 'High unmet units', 25, 1000000],
            ['high_delay_days', 'High supplier delay days', 7, 365],
            ['stale_days', 'Evidence maximum age days', 30, 365]] as const).map(([id, label, value, max]) =>
              <label key={id}>{label}<input name={id} type="number" required min={1} max={max} defaultValue={value} /></label>)}
          <button className="button" type="submit" disabled={busy || !canOperate}>Evaluate now</button>
        </div>
      </form>
      {page && <WorkflowNav sections={[["alert-inbox", "Alert inbox"], ...(detail ? [["alert-evidence", "Selected alert evidence"]] as const : [])]} />}
      {notice && <p role="status">{notice}</p>}
      {error && <p role="alert">{error} <button className="da-text-button" onClick={() => setRevision(value => value + 1)}>Retry inbox</button></p>}
      {loading && <div className="skeleton skeleton-chart" role="status" aria-label="Loading alerts" />}
      {page && <section className="panel cc-card workflow-target" id="alert-inbox" aria-label="Alert inbox">
        <h2>Alert inbox</h2>
        {!page.rows.length ? <p>No alerts match this scope.</p> :
          <div className="table-scroll da-table" tabIndex={0} role="region" aria-label="Alert list">
            <table><thead><tr>{['Alert', 'Severity', 'Status', 'Product', 'Store', 'Last detected'].map(value =>
              <th key={value} scope="col">{value}</th>)}</tr></thead><tbody>
              {page.rows.map(row => <tr key={row.id}><th scope="row"><button type="button" className="da-text-button"
                onClick={() => setSelected(row.id)}>{human(row.category)}</button></th><td><StatusTag value={row.severity} /></td><td><StatusTag value={row.status} /></td>
                <td>{row.product}</td><td>{row.store ?? 'Storeless'}</td><td>{formatTimestamp(row.last_seen)}</td></tr>)}
            </tbody></table></div>}
        <button className="da-text-button" type="button" disabled={offset === 0} onClick={() => setOffset(value => value - 50)}>Previous alerts</button>
        <button className="da-text-button" type="button" disabled={page.next_offset === null} onClick={() => setOffset(page.next_offset!)}>Next alerts</button>
      </section>}
      {detail && <section className="panel cc-card workflow-target" id="alert-evidence" aria-label="Alert evidence">
        <h2>{human(detail.category)} · {detail.product} / {detail.store ?? 'Storeless'}</h2>
        <p><strong>{ownerUrgency[detail.severity] ?? 'Review this alert'}</strong> · {ownerImpact[detail.category] ?? 'Review the evidence before acting.'}</p>
        <p>{detail.severity} · {detail.status} · Dataset v{detail.dataset_version} · Occurrence {detail.occurrence} · Opened {formatTimestamp(detail.opened_at)}</p>
        <p>Stock date {detail.evidence.stock_date ?? 'Unavailable'} · Forecast origin {detail.evidence.forecast_origin ?? 'Unavailable'} · Assessed {detail.evidence.assessment_date}</p>
        <p>{detail.evidence.impact ? `${detail.evidence.impact.estimated ? 'Estimated' : 'Observed'} impact: ${units(detail.evidence.impact.value)} ${detail.evidence.impact.unit}.` : 'Impact has no reliable quantity yet. Check the underlying evidence before acting.'}</p>
        <p><strong>Recommended action</strong> · {detail.action} <Link to={planningLink('/' + (decisionKinds[detail.category] === 'model_review' ? 'forecast-studio' : detail.module), workspace,
            { version: detail.dataset_version, product: detail.product, store: detail.store, origin: detail.evidence.forecast_origin })}>Open {decisionKinds[detail.category] === 'model_review' ? 'Forecast Studio' : human(detail.module.replaceAll('-', '_'))}</Link></p>
        {decisionKinds[detail.category] && (detail.status === 'open' || detail.status === 'acknowledged') &&
          <p><Link to={planningLink('/decisions', workspace, { version: detail.dataset_version, product: detail.product, store: detail.store, origin: detail.evidence.forecast_origin }, decisionKinds[detail.category])}>Review decision evidence</Link></p>}
        {canOperate && (detail.status === 'open' || detail.status === 'acknowledged') && <form className="cc-filters" key={detail.status} onSubmit={transition}>
          <label>Alert transition<select name="status">{detail.status === 'open' && <option value="acknowledged">Acknowledge</option>}
            <option value="resolved">Resolve</option><option value="dismissed">Dismiss</option></select></label>
          <label>Transition reason<input name="reason" required maxLength={500} /></label>
          <button className="button" type="submit" disabled={busy}>Save transition</button>
        </form>}
        <h3>Transition history</h3><ul className="workflow-timeline">{detail.history.map((event, i) => <li key={i}>
          {formatTimestamp(event.timestamp)} · {event.actor} · {event.state} · {event.reason}
        </li>)}</ul>
      </section>}
    </>}
  </div>
}
