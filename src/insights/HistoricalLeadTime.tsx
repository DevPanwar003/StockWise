import { units } from '../demand-analytics/api'

export const leadDate = (days: number) => new Date(Date.now() + days * 86400000).toISOString().slice(0, 10)

type Milestone = {
  status: 'available' | 'insufficient_evidence' | 'invalid_evidence'
  sample_count: number; minimum_samples: number; right_censored: number
  cancelled_before_milestone: number; invalid_lines: number
  latest_milestone_date: string | null; evidence_age_days: number | null
  mean_days: number | null; median_days: number | null; std_days: number | null
  p90_days: number | null; p95_days: number | null
}
export type HistoricalLeadTime = { as_of: string; first_receipt: Milestone; full_fulfillment: Milestone }

const show = (value: number | null) => value === null ? 'Unavailable' : units(value)

export function HistoricalLeadTimeEvidence({ data }: { data: HistoricalLeadTime }) {
  return <>
    <p className="da-panel-note">Historical lead-time estimates through {data.as_of} UTC. Calendar days from issue to delivery.
      Statistics use observed milestones. Open and cancelled lines without a milestone are counted separately.
      Completed deliveries may understate future lead times.</p>
    {([['First receipt', data.first_receipt], ['Full fulfillment', data.full_fulfillment]] as const).map(([label, entry]) =>
      <div key={label}>
        <p className="da-panel-note"><strong>{label}</strong> · {entry.sample_count} observed / {entry.minimum_samples} required ·
          {' '}{entry.right_censored} open without milestone · {entry.cancelled_before_milestone} cancelled before milestone.
          {entry.latest_milestone_date && <> Latest milestone {entry.latest_milestone_date} ({entry.evidence_age_days} days before cutoff).</>}</p>
        <p className="da-panel-note">{entry.status === 'available' ?
          <>Mean {show(entry.mean_days)} · Median {show(entry.median_days)} · Sample SD {show(entry.std_days)} ·
            {' '}P90 {show(entry.p90_days)} · P95 {show(entry.p95_days)} days.</> :
          entry.status === 'invalid_evidence' ? `Unavailable · ${entry.invalid_lines} invalid order lines.` :
            'Unavailable · Too few observed milestones.'}</p>
      </div>)}
  </>
}
