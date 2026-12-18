import { TableRegion } from './ui/TableRegion'
import { CurrencySelect } from './ui/CurrencySelect'
import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { StatusTag, WorkflowNav } from './ui/Workflow'
import { Link } from 'react-router-dom'
import { Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { formatCurrency, formatValue as fmt, summaryUnits as units } from './ui/format'
import { stockEvidenceLabel } from './InventorySourceNotice'
import './demand-analytics/demand.css'
import './command-center.css'
import MonitoringPanel from './MonitoringPanel'
import PilotValueEstimate from './PilotValueEstimate'

const kpis = [
  ['recorded_revenue', 'Recorded revenue', 'Recorded sales at confirmed currency', true],
  ['inventory_value', 'Working capital in stock', 'Inventory valued at trailing posted invoice costs', true],
  ['stockout_exposure', 'Stockout exposure', 'Forecast unmet units over 30 days', false],
  ['excess_stock', 'Excess stock', 'On-hand above 30-day forecast demand', false],
  ['blocked_capital', 'Blocked capital', 'Estimated value within inventory value', true],
  ['forecast_units', 'Demand outlook', 'Projected units over 30 days', false],
] as const
type Metric = { value: number | null; covered: number; series: number }
type Report = {
  dataset: { version: number; filename: string; as_of: string } | null; series: number; limited?: boolean; limit: number
  pending_decisions?: number
  alerts?: { counts: Record<string, number>; priority: {id: string; category: string; severity: string; product: string; store: string | null}[] }
  start: string; end: string; currency: string | null
  sales_coverage?: { start: string; end: string; records: number; observed_days: number }
  metrics: Record<typeof kpis[number][0], Metric>
  outlook: { date: string; units: number }[]
  purchasing: { orders: number | null; mapped: number; overdue: number; outstanding_costs?: Record<string, string> | null;
    delays: { order: string; product: string; store: string | null; promised_date: string; units: number }[] } | null
  rows: { product: string; store: string | null; stock: number | null; stock_source: string; stock_date: string | null;
    assessment_date: string; forecast_origin: string | null; forecast_note: string; unmet: number | null; excess: number | null;
    signals: string[]; warnings: string[] }[]
  recommendations: { product: string; store: string | null; urgency: string; quality: string; topic: string; title: string; action: string; module: string }[]
}
const metricRoutes = {
  recorded_revenue: ['/demand-analytics', 'Explore sales'], inventory_value: ['/insights', 'Review valuation evidence'],
  stockout_exposure: ['/inventory-risk', 'Assess stockout risk'], excess_stock: ['/inventory-risk', 'Review excess stock'],
  blocked_capital: ['/insights', 'Review blocked capital'], forecast_units: ['/forecast-studio', 'Open forecast tools'],
} as const
const recommendationKinds: Record<string, string> = { shortage: 'purchase', excess: 'excess_stock', forecast: 'model_review', supplier: 'supplier' }

export default function CommandCenter() {
  const [query, setQuery] = useState<object>({})
  const [dates, setDates] = useState({ start: '', end: '' })
  const [monitoringRevision, setMonitoringRevision] = useState(0)
  const refreshAfterMonitoring = useCallback(() => setMonitoringRevision(value => value + 1), [])
  const [report, setReport] = useState<Report | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  useEffect(() => {
    const controller = new AbortController()
    setLoading(true); setError(''); setReport(null)
    void (async () => {
      try {
        const response = await fetch('/api/command-center', { method: 'POST', signal: controller.signal,
          headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(query) })
        const data = await response.json()
        if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : data.detail?.[0]?.msg ?? 'Dashboard could not load.')
        if (!controller.signal.aborted) setReport(data)
      } catch (cause) {
        if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : 'Dashboard could not load.')
      } finally {
        if (!controller.signal.aborted) setLoading(false)
      }
    })()
    return () => controller.abort()
  }, [query, monitoringRevision])

  function apply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    setQuery({ product: fields.get('product') || null, store: fields.get('store') || null,
      start: fields.get('start') || null, end: fields.get('end') || null,
      currency: String(fields.get('currency') ?? '').toUpperCase() || null,
      confirmed_sales_currency: fields.has('confirmed') })
  }
  const coverage = report?.sales_coverage
  const fullPeriodFits = coverage && Date.parse(coverage.end) - Date.parse(coverage.start) < 366 * 86400000
  return <div className="demand-analytics command-center">
    <div className="overview-head da-heading"><div><h1>Business Command Center</h1>
      <p>Review demand, inventory exposure and purchasing exceptions.</p></div>
      {report?.dataset && <div className="da-version"><strong>Dataset v{report.dataset.version}</strong> · {report.dataset.filename}</div>}
    </div>
    <form className="panel da-filters" onSubmit={apply}>
      {coverage && <p>Active sales file: {coverage.start} to {coverage.end} · {units(coverage.records)} sales records · {units(coverage.observed_days)} observed {coverage.observed_days === 1 ? 'day' : 'days'}.
        {fullPeriodFits ? <> <button type="button" className="da-text-button" onClick={() => setDates({ start: coverage.start, end: coverage.end })}>Use full sales period</button></> :
          ' Choose a period of up to 366 calendar days.'} Apply filters to refresh the summary.</p>}
      <p className="da-panel-note">Choose the currency recorded in your sales file, then confirm it. This labels the source amounts without converting them.</p>
      <div className="cc-filters">
        <label>Exact product ID<input name="product" maxLength={4096} placeholder="All products" /></label>
        <label>Exact store ID<input name="store" maxLength={4096} placeholder="All stores" /></label>
        <label>Sales start<input type="date" name="start" value={dates.start}
          onChange={event => setDates({ ...dates, start: event.target.value })} /></label>
        <label>Sales end<input type="date" name="end" value={dates.end}
          onChange={event => setDates({ ...dates, end: event.target.value })} /></label>
        <label>Reporting currency<CurrencySelect name="currency" onChange={event => {
          const confirmed = event.currentTarget.form?.elements.namedItem('confirmed')
          if (confirmed instanceof HTMLInputElement) confirmed.checked = false
        }} /></label>
        <label className="cc-check"><input type="checkbox" name="confirmed" /> Source sales use this currency</label>
        <button type="submit" className="button" disabled={loading}>Apply filters</button>
      </div>
      <p className="da-panel-note">Dates filter recorded sales. Stock, forecasts and open purchase orders use the latest available evidence for the same exact series.</p>
    </form>
    {report?.dataset && !!report.series && !report.limited && <WorkflowNav sections={[
      ['cc-metrics', 'Business value'], ['cc-estimate', 'Estimate pilot ROI'], ['cc-recommendations', 'Recommendations'], ['cc-evidence', 'Series evidence'],
      ...(report.alerts ? [['cc-monitoring', 'Monitoring']] as const : []),
    ]} />}
    {report?.pending_decisions !== undefined && <section className="panel cc-card">
      <h2>Pending decisions</h2><p>{report.pending_decisions} pending in this product and store scope.</p>
      <Link to="/decisions">Open Decision Center</Link>
    </section>}
    {loading && <div className="skeleton skeleton-chart" role="status" aria-label="Loading command center" />}
    {error && <p role="alert" className="da-status da-error">{error} <button className="da-text-button" onClick={() => setQuery({ ...query })}>Retry</button></p>}
    {report && !report.dataset && <section className="panel empty"><h2>No active dataset</h2><Link className="button" to="/data-center">Open Data Center</Link></section>}
    {report?.dataset && (report.limited || !report.series) && <section className="panel empty"><h2>{report.limited ? 'Narrow the scope' : 'No matching series'}</h2>
      {report.limited && <p>{report.series} series matched. Select up to {report.limit}. To start, enter one exact product and store above. Use Demand Analytics for portfolio-wide recorded sales.</p>}</section>}
    {report?.dataset && !!report.series && !report.limited && <>
      <p className="da-panel-note">{report.start} to {report.end} recorded sales · {report.series} exact series. Blocked capital is included in inventory value.</p>
      {report.rows.some(row => row.stock_source === 'simulated') && <p className="da-panel-note">Stock exposure is illustrative where counts are simulated. Published reports may withhold stock totals until all selected series have eligible evidence.</p>}
      {(report.metrics.inventory_value?.value == null || report.metrics.blocked_capital?.value == null) && <p className="da-panel-note">
        To value inventory, select the currency of your posted invoices, map the exact stock item, reconcile a dated count, and match and post receipts and invoices. Use supplier quotes for planning new purchases.
        {' '}<Link to="/data-center#inventory-snapshots">Review stock counts</Link> · <Link to="/replenishment#rp-orders">Review purchase invoices</Link> · <Link to="/insights#supplier-management">Set up supplier quotes</Link>
      </p>}
      <h2 className="workflow-target" id="cc-metrics">Business value dashboard</h2>
      <section className="cc-kpis" aria-label="Executive metrics">
        {kpis.map(([id, label, description, monetary]) => {
          const item = report.metrics[id]
          return <article key={id} className="panel cc-card"><h2>{label}</h2>
            <strong>{monetary ? formatCurrency(item.value, report.currency) : fmt(item.value)}</strong>
            <p>{description}</p><small>{item.covered}/{item.series} series supported</small>
            {item.value === null && <StatusTag value="Incomplete evidence" tone="warning" />}
            <Link className="workflow-link" to={metricRoutes[id][0]}>{metricRoutes[id][1]}</Link></article>
        })}
        <article className="panel cc-card"><h2>Pending purchase orders</h2><strong>{fmt(report.purchasing?.orders ?? null)}</strong>
          <p>Unique issued orders with outstanding scoped lines</p><small>{report.purchasing?.mapped ?? 0}/{report.series} series mapped</small></article>
      </section>
      <section className="panel cc-card" aria-label="Outstanding purchasing costs"><h2>Outstanding purchasing costs</h2>
        <p>Agreed unit cost × unreceived quantities on issued orders. Excludes invoice tax, discounts and payments.</p>
        {report.purchasing?.outstanding_costs == null ? <p>Unavailable. Map every product and store in this scope to a stock item.</p>
          : Object.entries(report.purchasing.outstanding_costs).length
            ? <ul>{Object.entries(report.purchasing.outstanding_costs).map(([code, cost]) =>
              <li key={code}><strong>{formatCurrency(Number(cost), code)}</strong></li>)}</ul>
            : <p>No outstanding purchase commitments in this scope.</p>}
      </section>
      <PilotValueEstimate key={JSON.stringify(query)} currency={report.currency} />
      <div className="cc-grid">
        <section className="panel cc-card"><h2>Demand outlook</h2>
          {report.outlook.length ? <div role="region" aria-label="30-day forecast chart"><ResponsiveContainer width="100%" height={235}>
            <LineChart data={report.outlook}><XAxis dataKey="date" minTickGap={28} /><YAxis width={48} />
              <Tooltip formatter={value => units(Number(value))} /><Line dataKey="units" name="Forecast units" stroke="#6297ff" dot={false} /></LineChart>
          </ResponsiveContainer></div> : <p>Chart needs complete forecasts with a common assessment date.</p>}
        </section>
        <section className="panel cc-card"><h2>Supplier delays</h2>
          <p>{report.purchasing ? `${report.purchasing.overdue} overdue scoped lines across mapped series` : 'Purchasing evidence unavailable.'}</p>
          {report.purchasing?.delays.map(row => <p key={JSON.stringify(row)}><strong>{row.order}</strong> · {row.product} / {row.store ?? 'Storeless'} ·
            {' '}{units(row.units)} outstanding · promised {row.promised_date}</p>)}
          <Link to="/replenishment">Review purchasing</Link>
        </section>
      </div>
      {report.alerts && <section className="panel cc-card"><h2>Priority alerts</h2>
        <p>{Object.entries(report.alerts.counts).map(([name, count]) => count + ' ' + name).join(' · ')}</p>
        {report.alerts.priority.map(row => <p key={row.id}>{row.severity} · {row.category.replaceAll('_', ' ')} · {row.product} / {row.store ?? 'Storeless'}</p>)}
        <Link to="/alerts">Open Alert Center</Link>
      </section>}
      <section className="panel cc-card workflow-target" id="cc-recommendations"><h2>Prioritized recommendations</h2>
        {!report.recommendations.length && <p>No actions flagged in the available evidence.</p>}
        {report.recommendations.map(row => <article className="cc-action" key={JSON.stringify([row.product, row.store])}>
          <strong>{row.title}</strong><small>{row.product} / {row.store ?? 'Storeless'}</small>
          <div className="cc-tags"><StatusTag value={row.urgency} /><StatusTag value={row.quality} /></div>
          <p>{row.action}</p><Link to={'/' + row.module}>Open {row.module.replaceAll('-', ' ')}</Link>
          {report.pending_decisions !== undefined && recommendationKinds[row.topic] && <p><Link to={'/decisions?' + new URLSearchParams({
            kind: recommendationKinds[row.topic], product: row.product, store: row.store ?? '',
          })}>Review decision evidence</Link></p>}</article>)}
      </section>
      <section className="panel cc-card workflow-target" id="cc-evidence"><h2>Inventory health and forecast evidence</h2>
        <TableRegion className="da-table" label="Series evidence" mobileScroll>
          <table><thead><tr>{['Product', 'Store', 'On hand', 'Stock date', 'Forecast origin', 'Unmet', 'Excess', 'Drift and evidence'].map(x => <th key={x} scope="col">{x}</th>)}</tr></thead>
            <tbody>{report.rows.map(row => <tr key={JSON.stringify([row.product, row.store])}>
              <th scope="row">{row.product}</th><td>{row.store ?? 'Storeless'}</td>
              <td>{fmt(row.stock)}<small>{stockEvidenceLabel(row.stock, row.stock_source)} · {row.stock_date ?? 'Date unavailable'}</small></td>
              <td>{row.stock_date ?? 'Unknown'}<small>Assessed {row.assessment_date}</small></td>
              <td>{row.forecast_origin ?? 'Unknown'}</td><td>{fmt(row.unmet)}</td><td>{fmt(row.excess)}</td>
              <td><details><summary>{row.signals.length ? row.signals.join(', ').replaceAll('_', ' ') : 'Review evidence'}</summary>
                <p>{row.forecast_note}</p>{row.warnings.map(note => <p key={note}>{note}</p>)}</details></td></tr>)}</tbody>
          </table>
        </TableRegion>
      </section>
    </>}
    <div className="workflow-target" id="cc-monitoring"><MonitoringPanel onComplete={refreshAfterMonitoring} /></div>
  </div>
}
