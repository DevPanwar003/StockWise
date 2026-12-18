import { Link } from 'react-router-dom'
import { stockEvidenceLabel } from './InventorySourceNotice'
import { useSession } from './SessionGate'
import { useEffect, useRef } from 'react'
import { StatusTag } from './ui/Workflow'
import { EvidenceState } from './ui/PageState'
import { TableRegion } from './ui/TableRegion'
import { formatTimestamp, formatCurrency, formatValue, number, summaryUnits, percent as formatPercent } from './ui/format'

type Scope = { product: string | null; store: string | null }
type Quality = { name: string; status: string; holdout: Record<string, number | null> | null }
export type Snapshot = {
  id: number; cadence: string; status: string; period_start: string; period_end: string; captured_at: string; generated_at: string
  scope: Scope; currency: string | null; dataset: { version: number; filename: string; as_of: string } | null; series_count: number
  warnings: string[]; metrics: { metric: string; label: string; value: number | null; covered: number; series: number; provenance: string }[]
  series: { product: string; store: string | null; stock: number | null; stock_source: string; stock_date: string | null;
    unmet: number | null; excess: number | null; flags: string[]; forecast_origin: string | null;
    forecast_quality: Quality | null; monitoring: Record<string, { status: string }> }[]
  supplier: { currency?: string; limited: boolean; rows: { supplier_id: string; name: string; due_lines: number; otif_rate: number | null;
    on_time_rate: number | null; lead_mean_days: number | null; lead_samples: number }[] } | null
  purchasing: { orders: number | null; overdue: number | null } | null
  priority_decisions: { pending: number; rows: { id: string; action: string; scope: Scope }[] } | null
}

const unavailable = (value: number | null | undefined) => formatValue(value, summaryUnits)
const percent = (value: number | null) => formatValue(value, formatPercent)
const money = new Set(['recorded_revenue', 'inventory_value', 'blocked_capital'])
const local = (at: string) => formatTimestamp(at)

export default function ReportPreview({ report }: { report: Snapshot }) {
  const { can } = useSession()
  const preview = useRef<HTMLElement>(null)
  useEffect(() => { preview.current?.focus({ preventScroll: true }); preview.current?.scrollIntoView({ block: 'start' }) }, [report.id])
  const revenue = report.metrics.find(item => item.metric === 'recorded_revenue')
  const shortage = report.metrics.find(item => item.metric === 'stockout_exposure')?.value
  const excess = report.metrics.find(item => item.metric === 'excess_stock')?.value
  const overdue = report.purchasing?.overdue
  return <article ref={preview} tabIndex={-1} id="report-preview" className="panel cc-card report-print workflow-target" aria-label="Report preview">
    <header>
      <h2>{report.cadence} business report · #{report.id}</h2>
      <p>Sales included: {report.period_start} to {report.period_end} (both dates included, UTC) · <StatusTag value={report.status} /></p>
      <p>{report.scope.product ?? 'All products'} · {report.scope.store ?? 'All stores'} · {report.series_count} series</p>
      <p>{report.dataset ? 'Dataset v' + report.dataset.version + ' · ' + report.dataset.filename + ' · data through ' + report.dataset.as_of : 'Dataset unavailable'}</p>
      <p>{report.currency ? 'Report currency: ' + report.currency + '. Sales revenue requires a separate source-currency confirmation.' : 'No report currency selected. Confirm the currency in your sales file before reporting revenue.'}</p>
      <p>Evidence captured {local(report.captured_at)} · Published {local(report.generated_at)}</p>
      <div className="report-toolbar">
        {can('export') && <a className="button" href={'/api/reports/' + report.id + '/csv'} download>Download report CSV</a>} {' '}
        <button type="button" className="button" onClick={() => window.print()}>Print report</button>
      </div>
    </header>
    <section aria-label="Report at a glance" className="report-glance">
      <h3>Report at a glance</h3>
      <p>Recorded revenue <strong>{formatCurrency(revenue?.value, report.currency)}</strong> for the report period.</p>
      <ul>
        {overdue != null && overdue > 0 && <li>{summaryUnits(overdue)} overdue purchase lines. Confirm delivery dates with suppliers.</li>}
        {shortage != null && shortage > 0 && <li>{summaryUnits(shortage)} projected unmet units. Check stock and near-term supply before ordering.</li>}
        {excess != null && excess > 0 && <li>{summaryUnits(excess)} estimated excess units. Review planned purchases and dated stock counts.</li>}
        {(shortage == null || excess == null) && <li>Inventory risk coverage is incomplete. Check current counts and compatible forecasts for the report scope.</li>}
        {shortage === 0 && excess === 0 && overdue === 0 && <li>The captured evidence shows no projected shortage, excess, or overdue lines.</li>}
      </ul>
      <a className="workflow-link" href="#report-metrics">Jump to detailed metrics</a>
    </section>
    {report.status === 'partial' && <EvidenceState kind="unavailable">Partial snapshot. Recorded values remain available. Metrics without sufficient coverage are withheld, and the table shows the supported series count.</EvidenceState>}
    {report.warnings.length > 0 && <section><h3>Coverage and limitations</h3><ul>{report.warnings.map(warning => <li key={warning}>{warning}</li>)}</ul></section>}
    {report.metrics.some(item => money.has(item.metric) && item.value === null) && <section><h3>How to complete the financial evidence</h3>
      {report.metrics.some(item => item.metric === 'recorded_revenue' && item.value === null) && <p>Check the source selling prices and confirm their recorded currency in the report schedule.</p>}
      {report.metrics.some(item => item.metric !== 'recorded_revenue' && money.has(item.metric) && item.value === null) &&
        <p>Provide eligible stock counts and posted purchase invoice costs in the report currency. <Link to="/data-center#inventory-snapshots">Review stock counts</Link> · <Link to="/replenishment#rp-orders">Review purchase invoices</Link></p>}
      <p>Generate a new report after updating evidence. This saved report stays unchanged.</p>
    </section>}
    <section id="report-metrics" className="workflow-target"><h3>Business metrics</h3>
      <p>Revenue uses recorded sales in the period. Stock, forecasts and purchasing reflect evidence at capture. Blocked capital is included in inventory value.</p>
      <TableRegion className="da-table" label="Business metrics table" mobileScroll><table>
        <thead><tr><th>Metric</th><th>Value</th><th>Provenance</th><th>Series covered</th></tr></thead>
        <tbody>{report.metrics.map(item => <tr key={item.metric}><th scope="row">{item.label}</th>
          <td>{money.has(item.metric) ? formatCurrency(item.value, report.currency) : unavailable(item.value)}</td>
          <td>{item.provenance}</td><td>{item.covered} / {item.series}</td></tr>)}</tbody>
      </table></TableRegion>
    </section>
    <section><h3>Inventory health and forecast quality</h3>
      {!report.series.length ? <EvidenceState kind="unavailable">Series evidence unavailable.</EvidenceState> : <TableRegion className="da-table" label="Inventory health and forecasts table" mobileScroll><table>
        <thead><tr><th>Exact series</th><th>On hand</th><th>Projected shortages</th><th>Estimated excess</th><th>Forecast evidence</th></tr></thead>
        <tbody>{report.series.map(row => <tr key={JSON.stringify([row.product, row.store])}>
          <th scope="row">{row.product} / {row.store ?? 'Storeless'}</th>
          <td>{unavailable(row.stock)}<small>{stockEvidenceLabel(row.stock, row.stock_source)} · {row.stock_date ?? 'Date unavailable'}</small>
            <small>{row.flags.map(flag => flag.replaceAll('_', ' ')).join(', ')}</small></td>
          <td>{unavailable(row.unmet)}</td><td>{unavailable(row.excess)}</td>
          <td>{row.forecast_quality?.name ?? 'Unavailable'}{row.forecast_origin && ' · origin ' + row.forecast_origin}
            <small title={row.forecast_quality?.holdout?.mae?.toString()}>Holdout MAE {formatValue(row.forecast_quality?.holdout?.mae, value => number(value, 3))}</small>
            <small>{Object.entries(row.monitoring).filter(([, value]) => value.status === 'detected').map(([key]) => key).join(', ')}</small></td>
        </tr>)}</tbody>
      </table></TableRegion>}
    </section>
    <section><h3>Purchasing and supplier performance</h3>
      <p>Recorded outstanding orders {unavailable(report.purchasing?.orders)} · Overdue lines {unavailable(report.purchasing?.overdue)}</p>
      {!report.supplier?.rows.length ? <EvidenceState kind="unavailable">Comparable supplier evidence unavailable.</EvidenceState> : <TableRegion className="da-table" label="Supplier performance table"><table>
        <thead><tr><th>Supplier ({report.supplier.currency})</th><th>Due lines</th><th>On time</th><th>OTIF</th><th>Mean lead days</th></tr></thead>
        <tbody>{report.supplier.rows.map(row => <tr key={row.supplier_id}><th scope="row">{row.name}</th>
          <td>{row.due_lines}</td><td>{percent(row.on_time_rate)}</td><td>{percent(row.otif_rate)}</td>
          <td>{unavailable(row.lead_mean_days)} ({row.lead_samples} observations)</td></tr>)}</tbody>
      </table></TableRegion>}
    </section>
    <section><h3>Priority decisions</h3>
      <p>{report.priority_decisions ? report.priority_decisions.pending + ' pending intents at capture · up to ten shown' : 'Decision evidence unavailable.'}</p>
      <ul>{report.priority_decisions?.rows.map(item => <li key={item.id}>{item.action} · {item.scope.product} / {item.scope.store ?? 'Storeless'}</li>)}</ul>
    </section>
  </article>
}
