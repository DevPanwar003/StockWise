import { stockEvidenceLabel } from '../InventorySourceNotice'
import { CurrencySelect } from '../ui/CurrencySelect'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { amount, units } from '../demand-analytics/api'

type Evidence = {
  on_hand_units: number | null; snapshot_date: string | null; stock_source: string; stock_provenance?: string; age_days?: number | null
  forecast_units: number | null; forecast_status: string; abc: string | null; xyz: string | null
  observed_sales_days: number; first_unmet_day: number | null; forecast_unmet_units: number | null
  excess_units: number | null; confirmed_zero_days: number; review_days: number; monitoring_priority: string
  comparable_quotes: number | null; lowest_quoted_suppliers: string[]
}
type Recommendation = {
  product: string; store: string | null; topic: string; urgency: string; quality: string
  title: string; why: string; action: string; module: 'replenishment' | 'inventory-risk' | 'forecast-studio' | 'model-lab' | 'insights'
  impact: { value: number; currency: string; kind: string } | null; evidence: Evidence; warnings: string[]
}
type Report = { as_of: string; series: number; limited: boolean; rows: Recommendation[] }
const topics = { shortage: 'Shortage', excess: 'Excess stock', evidence: 'Evidence gap', forecast: 'Forecast change', supplier: 'Supplier quotes' }
const routes = { replenishment: 'Replenishment', 'inventory-risk': 'Inventory Risk', 'forecast-studio': 'Forecast Studio',
  'model-lab': 'Model Lab', insights: 'ABC–XYZ and supplier evidence' }
const count = (value: number | null) => value === null ? 'Unavailable' : units(value)

export function ExecutiveRecommendations({ scope }: { scope: object }) {
  const [currency, setCurrency] = useState('')
  const [penalty, setPenalty] = useState('')
  const [lead, setLead] = useState('')
  const [urgency, setUrgency] = useState('')
  const [topic, setTopic] = useState('')
  const [report, setReport] = useState<Report | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const pending = useRef<AbortController | null>(null)
  useEffect(() => () => pending.current?.abort(), [])

  function reset() {
    pending.current?.abort(); setReport(null); setError(''); setLoading(false)
  }

  async function evaluate(event: FormEvent) {
    event.preventDefault()
    reset()
    const controller = new AbortController()
    pending.current = controller
    setLoading(true)
    try {
      const response = await fetch('/api/insights/recommendations', {
        method: 'POST', signal: controller.signal, headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...scope, currency: currency || undefined,
          stockout_penalty: penalty || undefined, lead_days: lead || undefined }),
      })
      const data = await response.json()
      if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : data.detail?.[0]?.msg ?? 'Recommendations are unavailable.')
      if (!controller.signal.aborted) setReport(data as Report)
    } catch (cause) {
      if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : 'Recommendations are unavailable.')
    } finally {
      if (!controller.signal.aborted) setLoading(false)
    }
  }

  const visible = report?.rows.filter(row => (!topic || row.topic === topic) && (!urgency || row.urgency === urgency)) ?? []
  return <section className="panel ins-results" aria-labelledby="ins-executive">
    <header className="panel-head"><div><h2 id="ins-executive">Executive recommendations</h2>
      <p>Review prioritized actions for up to 20 exact product–store pairs in the selected scope.</p></div></header>
    <form className="ins-class-controls" onSubmit={evaluate}>
      <label>Recommendation lead days<input type="number" min="1" max="30" step="1" value={lead}
        onChange={event => { reset(); setLead(event.target.value) }} /></label>
      <label>Impact currency<CurrencySelect required={penalty !== ''}
        value={currency} onChange={event => { reset(); setCurrency(event.target.value.toUpperCase()) }} /></label>
      <label>Assumed stockout cost per unit<input type="number" min="0" max="100000" step=".01" value={penalty}
        onChange={event => { reset(); setPenalty(event.target.value) }} /></label>
      <button type="submit" className="button" disabled={loading}>Evaluate recommendations</button>
    </form>
    <p className="da-panel-note">Ranked by urgency, evidence quality, then estimated exposure in the declared currency.
      Use a common currency for entered ABC–XYZ costs and the penalty. Exposure types are shown separately and have no combined total.</p>
    {loading && <p className="da-panel-note" role="status">Checking recommendation evidence…</p>}
    {error && <p className="da-panel-note" role="alert">{error}</p>}
    {report && (report.limited ? <p className="da-panel-note">Narrow the product or store scope. {report.series} pairs match and the ranking limit is 20.</p> : <>
      <div className="ins-class-controls">
        <label>Recommendation urgency<select value={urgency} onChange={event => setUrgency(event.target.value)}>
          <option value="">All urgency levels</option>{['critical', 'high', 'medium', 'low'].map(value =>
            <option key={value} value={value}>{value}</option>)}</select></label>
        <label>Recommendation topic<select value={topic} onChange={event => setTopic(event.target.value)}>
          <option value="">All topics</option>{Object.entries(topics).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
      </div>
      <p className="da-panel-note">Assessment {report.as_of} · {visible.length} matching recommendations across {report.series} assessed pairs.</p>
      {!visible.length && <p className="da-panel-note">No recommendations match these filters.</p>}
      {visible.map(row => <article key={JSON.stringify([row.product, row.store])} className="ins-finding">
        <header><h3>{row.title}</h3><span className="ins-tag">{row.urgency} · {row.quality}</span></header>
        <p>{row.product}{row.store !== null ? ' · ' + row.store : ''} · {row.why}</p>
        <p>{row.action}</p>
        {row.impact && <p>{row.impact.kind === 'assumed_stockout_cost' ? 'Estimated stockout cost' : 'Quote-based excess value'}
          {' '}{amount(row.impact.value)} {row.impact.currency}</p>}
        <Link className="da-text-button" to={row.module === 'insights' ? '#ins-abc-xyz' : '/' + row.module}>Open {routes[row.module]}</Link>
        <details><summary>Supporting metrics and warnings</summary>
          <p>{stockEvidenceLabel(row.evidence.on_hand_units, row.evidence.stock_source, row.evidence.stock_provenance, row.evidence.age_days)}{row.evidence.on_hand_units !== null && ' · ' + count(row.evidence.on_hand_units) + ' units'} as of {row.evidence.snapshot_date ?? 'unknown'} · {count(row.evidence.forecast_units)} forecast units ·
            {' '}{count(row.evidence.forecast_unmet_units)} projected unmet units · {count(row.evidence.excess_units)} excess units.</p>
          <p>First forecast unmet day {count(row.evidence.first_unmet_day)} · {row.evidence.observed_sales_days} observed sales days ·
            {' '}{row.evidence.confirmed_zero_days} confirmed trailing zero days · ABC {row.evidence.abc ?? 'unclassified'} · XYZ {row.evidence.xyz ?? 'unclassified'}.</p>
          <p>{row.evidence.monitoring_priority} monitoring priority · {row.evidence.review_days}-day advisory review cadence.</p>
          {row.evidence.comparable_quotes !== null && <p>{row.evidence.comparable_quotes} comparable supplier quotes.
            {row.evidence.lowest_quoted_suppliers.length > 0 && ' Lowest quoted supplier(s): ' + row.evidence.lowest_quoted_suppliers.join(', ') + '.'}</p>}
          {row.warnings.map(warning => <p key={warning}>{warning}</p>)}
        </details>
      </article>)}
    </>)}
  </section>
}
