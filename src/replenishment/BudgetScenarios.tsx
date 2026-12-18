import { useEffect, useRef, useState } from 'react'
import { TableRegion } from '../ui/TableRegion'
import { amount, formatValue, percent, summaryUnits } from '../ui/format'
import { compareBudget } from './api'

type Outcome = {
  fill_rate: number | null; unmet_units: number; stockout_series_days: number
  ending_excess_units: number | null; average_stock_value_cents: number | null
}
type Comparison = {
  scenarios: { id: string; budget_cents: number; outcome: Outcome | null; purchase_cost_cents: number | null
    lower_demand_fill: number | null; higher_demand_fill: number | null; allocation_status: string }[]
  requirements: { target: number; budget_cents: number | null; purchase_cost_cents: number | null }[]
  uses_estimated_costs: boolean; uses_simulated_stock: boolean; uses_estimated_stock: boolean
}
const labels: Record<string, string> = {
  current: 'Current budget', plus_25: 'Budget +25%', plus_50: 'Budget +50%',
  custom: 'Custom budget', policy_bound: 'Full policy funding',
}
const cash = (cents: number | null | undefined) => formatValue(cents, value => amount(value / 100))
const ratio = (value: number | null | undefined) => formatValue(value, percent)

export default function BudgetScenarios({ inputs, target }: { inputs: object; target: number }) {
  const [custom, setCustom] = useState('')
  const [report, setReport] = useState<Comparison>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const pending = useRef<AbortController | null>(null)
  useEffect(() => () => pending.current?.abort(), [])

  async function run() {
    if (custom !== '' && (!/^\d+(\.\d{1,2})?$/.test(custom) || Number(custom) > 1_000_000_000)) {
      setError('Enter a nonnegative custom budget, up to 1 billion, with at most two decimal places.')
      return
    }
    const controller = new AbortController()
    pending.current?.abort()
    pending.current = controller
    setBusy(true); setError(''); setReport(undefined)
    try {
      const response = await compareBudget<Comparison>(controller.signal, inputs, custom)
      if (!controller.signal.aborted) setReport(response)
    } catch (failure) {
      if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : 'Could not compare budgets.')
    } finally {
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  const current = report?.scenarios[0]?.outcome?.fill_rate
  return <section className="panel cc-card" aria-label="Budget and service scenarios">
    <h2>Budget and service scenarios</h2>
    <p>Compare the same items, forecast, delivery dates, supplier constraints, and manual commitments. Each scenario uses one shared budget. Use the same currency as the plan.</p>
    <label>Custom comparison budget (optional)
      <input inputMode="decimal" value={custom} disabled={busy} onChange={event => { setCustom(event.target.value); setReport(undefined); setError('') }}
        onKeyDown={event => { if (event.key === 'Enter') event.preventDefault() }} />
    </label>
    <button className="button" type="button" disabled={busy} onClick={() => void run()}>{busy ? 'Comparing budgets…' : 'Compare budgets'}</button>
    {error && <p role="alert">{error}</p>}
    {report && <>
      {report.uses_simulated_stock && <p>Illustrative projection using simulated inventory.</p>}
      {report.uses_estimated_stock && <p>Some starting inventory counts are estimates.</p>}
      {report.uses_estimated_costs && <p>Some costs use selling-price proxies. Verify supplier quotes before making a commitment.</p>}
      {current != null && current + 1e-12 < target && <p role="status">Current budget projects {percent(current)} fill, below the {percent(target)} comparison threshold. Review the alternatives and supply timing before committing.</p>}
      {current == null && <p>Current budget fill is unavailable. Check for missing stock, forecast or costs, zero demand, and blocked commitments.</p>}
      <p>Fill is forecast units fulfilled across lead time and review. The stress columns replay the same orders with 20% less or more demand. These scenarios are sensitivity checks. Actual demand and delivery can differ.</p>
      <TableRegion className="da-table" label="Budget scenario comparison" mobileScroll><table>
        <thead><tr>{['Scenario', 'Budget', 'Estimated fill', 'Fill at −20% / +20% demand', 'Unmet units', 'Stockout series-days',
          'Ending units above buffer', 'Purchase cost', 'Average stock value'].map(label => <th key={label} scope="col">{label}</th>)}</tr></thead>
        <tbody>{report.scenarios.map(row => <tr key={row.id}><th scope="row">{labels[row.id]}</th><td>{cash(row.budget_cents)}</td>
          <td>{ratio(row.outcome?.fill_rate)}<small>{row.allocation_status.replaceAll('_', ' ')}</small></td>
          <td>{ratio(row.lower_demand_fill)} / {ratio(row.higher_demand_fill)}</td>
          <td>{formatValue(row.outcome?.unmet_units, summaryUnits)}</td><td>{formatValue(row.outcome?.stockout_series_days, summaryUnits)}</td>
          <td>{formatValue(row.outcome?.ending_excess_units, summaryUnits)}</td><td>{cash(row.purchase_cost_cents)}</td>
          <td>{cash(row.outcome?.average_stock_value_cents)}</td></tr>)}</tbody>
      </table></TableRegion>
      <h3>Budget requirements by fill goal</h3>
      <p>Lowest tested budget meeting each goal on the base forecast. Purchase cost shows the demonstrated spend. The tested budgets provide an estimate of what could work within this policy.</p>
      <ul>{report.requirements.map(row => <li key={row.target}>
        {percent(row.target)} fill · {row.budget_cents == null ? 'No tested budget met this goal' :
          `${cash(row.budget_cents)} budget · ${cash(row.purchase_cost_cents)} purchase cost`}
      </li>)}</ul>
      <p>Average stock value uses daily closing inventory at the chosen unit costs. Ending units above buffer use the plan’s safety stock. The nominal safety-stock service input remains separate from estimated fill.</p>
    </>}
  </section>
}
