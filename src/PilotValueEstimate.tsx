import { useState, type FormEvent } from 'react'
import { formatCurrency, percent } from './ui/format'

export function estimatePilotValue(units: number, contribution: number, release: number, annualRate: number, cost: number) {
  if (![units, contribution, release, annualRate, cost].every(value => Number.isFinite(value) && value >= 0)) return null
  const holding = release * (annualRate / 100) * (30 / 365)
  const avoidedLoss = units * contribution
  const savings = avoidedLoss + holding
  const net = savings - cost
  const roi = cost > 0 ? net / cost : null
  if (![holding, avoidedLoss, savings, net, roi ?? 0].every(Number.isFinite)) return null
  return { holding, avoidedLoss, savings, net, roi }
}

const fields = [
  ['units', 'Additional sales fulfilled (units)', 'Use the estimated difference in unmet units between two comparable 30-day plans.'],
  ['contribution', 'Contribution per additional unit', 'Selling price less the incremental cost to sell the unit.'],
  ['release', 'Average reduction in inventory value', 'Value the average stock reduction at purchase cost. Only the holding-cost reduction contributes to savings.'],
  ['rate', 'Annual holding cost (%)', 'Use a rate supported by your storage, insurance and capital costs.'],
  ['cost', 'Incremental pilot costs', 'Include rollout and other costs over 30 days. Exclude costs already deducted from unit contribution.'],
] as const

export default function PilotValueEstimate({ currency }: { currency: string | null }) {
  const [estimate, setEstimate] = useState<ReturnType<typeof estimatePilotValue>>(null)
  function calculate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const entries = new FormData(event.currentTarget)
    const values = fields.map(([name]) => {
      const value = entries.get(name)
      return typeof value === 'string' && value.trim() ? Number(value) : NaN
    })
    setEstimate(estimatePilotValue(values[0], values[1], values[2], values[3], values[4]))
  }
  return <section className="panel cc-card workflow-target" id="cc-estimate" aria-label="Pilot value estimate">
    <h2>What could the pilot save in 30 days?</h2>
    <p>Scenario estimate based on your inputs. Compare the same products, stores and 30-day period. Enter zero only when an assumption is zero.</p>
    {!currency ? <p>Choose and apply a reporting currency above to enter consistent monetary assumptions.</p> :
      <form onSubmit={calculate} onChange={() => setEstimate(null)}>
        <p>Use {currency} for all monetary inputs.</p>
        <div className="cc-filters pilot-assumptions">
          {fields.map(([name, label, help]) => <label key={name}>{label}
            <input name={name} type="number" min="0" step="any" required aria-label={label} aria-describedby={'pilot-' + name} />
            <small id={'pilot-' + name}>{help}</small>
          </label>)}
        </div>
        <button type="submit" className="button">Estimate 30-day value</button>
      </form>}
    {estimate && <div role="status" className="pilot-estimate">
      <p>Estimated contribution from additional sales: {formatCurrency(estimate.avoidedLoss, currency)}</p>
      <p>Estimated avoided holding cost: {formatCurrency(estimate.holding, currency)}</p>
      <p>Estimated gross benefit: {formatCurrency(estimate.savings, currency)} · Estimated net benefit: {formatCurrency(estimate.net, currency)}</p>
      <p>Estimated ROI: {estimate.roi === null ? 'Unavailable with zero pilot costs' : percent(estimate.roi)}</p>
    </div>}
    <details><summary>How the estimate works</summary>
      <p>Estimated gross benefit equals additional units fulfilled × contribution per unit, plus average inventory value reduction × annual holding rate × 30 ÷ 365.
        Net benefit deducts incremental pilot costs. ROI divides net benefit by those costs.</p>
    </details>
  </section>
}
