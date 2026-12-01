import { useEffect, useState } from 'react'
import { percent, units } from '../demand-analytics/api'
import './insights.css'

const fields = [
  ['a_review', 'A review days', '3'], ['b_review', 'B review days', '7'],
  ['c_review', 'C review days', '14'], ['exception_review', 'Maximum days between exception reviews', '2'],
  ['a_service', 'A service fraction', '.98'], ['b_service', 'B service fraction', '.95'],
  ['c_service', 'C service fraction', '.90'],
] as const
const defaults = Object.fromEntries(fields.map(([key, , value]) => [key, value]))

type Policy = {
  review_days: number; service_target: number | null; strategy: string; monitoring_priority: string
  warnings: string[]; forecast_note: string
  evidence: {
    abc: string | null; xyz: string | null; value_contribution: number | null; coverage: number; cv: number | null
    profile: { pattern: string; zero_frequency: number }; observed_days: number
    forecast: { name: string; status: string; origin: string } | null
    drift_signals: string[]; lead_days: number | null; supplier_minimum: number; supplier_maximum: number
  }
}

export function InventoryPolicy({ scope, leadDays }: { scope: object; leadDays?: number }) {
  const [draft, setDraft] = useState<Record<string, string>>(defaults)
  const [lead, setLead] = useState('')
  const [submission, setSubmission] = useState<{ key: string; payload: string } | null>(null)
  const [result, setResult] = useState<Policy | null>(null)
  const [error, setError] = useState('')
  const key = JSON.stringify([scope, leadDays, draft, lead])
  const current = submission?.key === key

  useEffect(() => {
    if (!current || !submission) return
    setResult(null); setError('')
    const controller = new AbortController()
    async function load(payload: string) {
      try {
        const response = await fetch('/api/insights/inventory-policy', {
          method: 'POST', signal: controller.signal, headers: { 'Content-Type': 'application/json' }, body: payload,
        })
        const data = await response.json()
        if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : data.detail?.[0]?.msg ?? 'Policy evidence is unavailable.')
        if (!controller.signal.aborted) setResult(data as Policy)
      } catch (cause) {
        if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : 'Policy evidence is unavailable.')
      }
    }
    void load(submission.payload)
    return () => controller.abort()
  }, [current, submission])

  return <details className="da-table-details">
    <summary>Inventory policy advice</summary>
    <p className="da-panel-note">Review and service targets are configurable planning assumptions. This advice leaves plan settings,
      overrides and order quantities in place. Service targets are nominal and require separate safety-stock evidence.</p>
    <div className="ins-class-controls">
      <label>Advisory supplier lead days<input form="" type="number" min={1} max={30} step={1} value={lead}
        placeholder={leadDays?.toString() ?? 'Not configured'} onChange={event => setLead(event.target.value)} /></label>
      <details>
        <summary>Configure policy defaults</summary>
        {fields.map(([field, label]) => {
          const service = field.endsWith('_service')
          return <label key={field}>{label}<input form="" required type="number" min={service ? .5 : 1}
            max={service ? .999 : 30} step={service ? .001 : 1} value={draft[field]}
            onChange={event => setDraft({ ...draft, [field]: event.target.value })} /></label>
        })}
      </details>
      <button className="button" type="button" onClick={() => {
        setResult(null); setError('')
        setSubmission({ key, payload: JSON.stringify({ ...scope, lead_days: lead ? Number(lead) : leadDays, defaults: draft }) })
      }}>Evaluate policy</button>
    </div>
    {current && error && <p className="da-panel-note" role="alert">{error}</p>}
    {current && !result && !error && <p className="da-panel-note" role="status">Checking policy evidence…</p>}
    {current && result && <div className="ins-class-evidence">
      <strong>{result.strategy}</strong>
      <p>{result.review_days}-day review · {result.service_target === null ? 'Service target unavailable' :
        percent(result.service_target) + ' nominal service target'} · {result.monitoring_priority} monitoring priority</p>
      <p>ABC {result.evidence.abc ?? 'unclassified'} · XYZ {result.evidence.xyz ?? 'unclassified'} ·
        {' '}{result.evidence.profile.pattern.replaceAll('_', ' ')} profile · {result.evidence.observed_days} observed days ·
        {' '}{percent(result.evidence.coverage)} coverage · {percent(result.evidence.profile.zero_frequency)} zero demand.</p>
      <p>{result.evidence.forecast?.name ?? 'Forecast unavailable'} · {result.forecast_note}
        {result.evidence.cv !== null && ' CV ' + units(result.evidence.cv) + '.'}
        {result.evidence.drift_signals.length > 0 && ' Signals: ' + result.evidence.drift_signals.join(', ') + '.'}</p>
      {result.warnings.length > 0 && <ul>{result.warnings.map(warning => <li key={warning}>{warning}</li>)}</ul>}
    </div>}
  </details>
}
