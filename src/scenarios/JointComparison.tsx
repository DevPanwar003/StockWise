import { amount, percent, units } from '../demand-analytics/api'
import { DailyProjection, type Daily } from './ScenarioDaily'

type Metrics = { purchasing: number; transfer: number; holding: number; shortage: number;
  total: number | null; unmet: number; fill_rate: number | null; ending_inventory: number; service_attained: boolean | null }
export type JointResult = {
  status: string; reason?: string | null; currency?: string; service_target?: number; budget?: number
  estimated_savings?: number | null; remaining_budget?: number
  strategies: { key: string; status: string; runtime_ms: number; metrics: Metrics | null }[]
  daily?: Record<string, Daily[]>
  orders?: { supplier: string | null; term_id: string; quantity: number; manual: boolean; arrival_day: number }[]
  transfers?: { donor: string; recipient: string; quantity: number; arrival_day: number }[]
}

const labels: Record<string, string> = { baseline: 'Baseline', purchase_only: 'Purchase only',
  transfer_only: 'Transfer only', sequential: 'Sequential purchase and transfer', joint: 'Joint optimization' }
const show = (value: number | null | undefined, format = units) => value == null ? 'Unavailable' : format(value)

export function JointComparison({ result }: { result: JointResult }) {
  return <section className="panel sc-evidence" aria-label="Joint cost and service comparison">
    <header className="panel-head"><div><h2>Joint cost and service comparison</h2>
      <p>Same modified demand, starting inventory, dated receipts and manual commitments for all strategies.</p></div></header>
    {result.reason && <p className="da-panel-note">{result.status.replaceAll('_', ' ')} · {result.reason}</p>}
    {result.strategies.length > 0 && <>
      <p className="da-panel-note">Portfolio unit-fill target {show(result.service_target, percent)} ·
        Acquisition budget {show(result.budget, amount)} {result.currency} · Joint budget remaining {show(result.remaining_budget, amount)}. Costs are estimates. The service target is enforced by the joint solver.</p>
      <div className="table-scroll da-table sc-table" role="region" aria-label="Optimization strategy results" tabIndex={0}>
        <table><thead><tr><th scope="col">Strategy</th><th>Status</th><th>Purchasing</th><th>Transfers</th><th>Holding</th>
          <th>Shortage cost</th><th>Total cost</th><th>Unmet units</th><th>Fill rate</th><th>Ending stock</th><th>Meets target</th><th>Runtime (ms)</th></tr></thead>
          <tbody>{result.strategies.map(row => <tr key={row.key}><th scope="row">{labels[row.key]}</th>
            <td>{row.status.replaceAll('_', ' ')}</td>
            {[row.metrics?.purchasing, row.metrics?.transfer, row.metrics?.holding, row.metrics?.shortage, row.metrics?.total]
              .map((value, index) => <td key={index}>{show(value, amount)}</td>)}
            <td>{show(row.metrics?.unmet)}</td><td>{show(row.metrics?.fill_rate, percent)}</td>
            <td>{show(row.metrics?.ending_inventory)}</td>
            <td>{row.metrics?.service_attained == null ? 'Unavailable' : row.metrics.service_attained ? 'Yes' : 'No'}</td>
            <td>{show(row.runtime_ms)}</td></tr>)}</tbody></table>
      </div>
      <p className="da-panel-note">Estimated savings versus sequential: {show(result.estimated_savings, amount)} {result.currency}.
        A savings figure requires both strategies to meet the target.</p>
    </>}
    {result.orders?.map(row => <p className="da-panel-note" key={row.term_id}>{row.supplier ?? 'Supplier'} · {units(row.quantity)} units ·
      {' '}{row.manual ? 'Manual commitment' : 'New purchase'} · Arrival day {row.arrival_day}.</p>)}
    {result.transfers?.map(row => <p className="da-panel-note" key={JSON.stringify([row.donor, row.recipient])}>{row.donor} → {row.recipient} · {units(row.quantity)} units · Arrival day {row.arrival_day}.</p>)}
    {Object.entries(result.daily ?? {}).map(([store, rows]) => <DailyProjection key={store} label={'Joint ' + store} rows={rows} />)}
    <p className="da-panel-note">Limits: one product, one purchase destination, up to eight stores, 20 supplier offers and 20 transfer routes,
      and up to 30 days. Donors dispatch from opening stock and preserve their reserves. The budget covers purchases and transfers.</p>
  </section>
}
