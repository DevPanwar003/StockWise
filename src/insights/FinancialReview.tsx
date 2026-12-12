import { formatCurrency } from '../ui/format'
import { CurrencySelect } from '../ui/CurrencySelect'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { amount, percent, units } from '../demand-analytics/api'

const metrics = [
  ['recorded_revenue', 'Recorded sales revenue', 'Observed selling prices × recorded units'],
  ['quoted_cogs', 'Estimated cost of goods sold', 'Recorded units × entered purchase quote'],
  ['current_inventory_value', 'Current inventory valuation', 'Observed on-hand units × entered purchase quote'],
  ['working_capital', 'Working capital in stock', 'Same on-hand valuation estimate'],
  ['average_inventory_value', 'Average daily inventory value', 'Observed daily stock × entered purchase quote'],
  ['turnover', 'Period inventory turnover', 'Estimated cost of goods sold ÷ average daily inventory value'],
  ['annual_holding_cost', 'Estimated annual holding cost', 'Current stock value × assumed annual carrying rate'],
  ['estimated_stockout_cost', 'Estimated stockout cost', 'Forecast unmet units × assumed penalty'],
  ['estimated_gross_margin', 'Estimated gross margin', 'Recorded sales revenue minus quote-based cost of goods sold'],
  ['gross_margin_rate', 'Estimated gross margin rate', 'Estimated gross margin ÷ recorded sales revenue'],
  ['gmroi', 'Period GMROI', 'Estimated gross margin ÷ average daily inventory value'],
] as const
type Report = Record<typeof metrics[number][0], number | null> & {
  start: string; end: string; currency: string; currency_matched: boolean; forecast_days: number
  observed_sales_days: number; period_days: number; inventory_days: number; forecast_unmet_units: number | null
  warnings: string[]; forecast_note: string
  valuation_source: 'entered_quote' | 'net_historical_invoice_average' | null
  valuation_period: { start: string; end: string } | null
  acquisition: { start: string; end: string; net_units: number; credited_units: number; documents: number; net_purchase_cost: string; net_tax: string; net_discount: string } | null
}
type Scope = {
  version: number; product: string; store: string | null; category?: string; lookback: number
  quote?: { product: string; store: string | null; unit_cost: string }
}

export function FinancialReview({ scope }: { scope: Scope }) {
  const [currency, setCurrency] = useState('')
  const [matched, setMatched] = useState(false)
  const [rate, setRate] = useState('')
  const [penalty, setPenalty] = useState('')
  const [horizon, setHorizon] = useState('30')
  const [report, setReport] = useState<Report | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const pending = useRef<AbortController | null>(null)

  useEffect(() => () => pending.current?.abort(), [])

  function reset() {
    pending.current?.abort()
    setReport(null); setError(''); setLoading(false)
  }

  async function calculate(event: FormEvent) {
    event.preventDefault()
    reset()
    const controller = new AbortController()
    pending.current = controller
    setLoading(true)
    try {
      const response = await fetch('/api/insights/financial', {
        method: 'POST', signal: controller.signal, headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...scope, currency, currency_matched: matched,
          carrying_rate: rate || undefined, stockout_penalty: penalty || undefined, forecast_days: horizon }),
      })
      const data = await response.json()
      if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : data.detail?.[0]?.msg ?? 'Financial evidence is unavailable.')
      if (!controller.signal.aborted) setReport(data as Report)
    } catch (cause) {
      if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : 'Financial evidence is unavailable.')
    } finally {
      if (!controller.signal.aborted) setLoading(false)
    }
  }

  return <details className="da-table-details">
    <summary>Financial intelligence</summary>
    <p className="da-panel-note">Recorded revenue reflects sales records. Posted invoice amounts are purchasing records. Stock valuation, margins, holding costs and stockout costs are estimates.
      {' '}{scope.quote ? 'Using the quote entered in ABC–XYZ.' : 'Using matching historical invoice costs when available.'}</p>
    <form className="ins-class-controls" onSubmit={calculate}>
      <label>Estimate currency<CurrencySelect required value={currency}
        onChange={event => { reset(); setMatched(false); setCurrency(event.target.value.toUpperCase()) }} /></label>
      <label>Annual carrying fraction<input type="number" min="0" max="1" step=".001" placeholder="e.g. 0.20" value={rate}
        onChange={event => { reset(); setRate(event.target.value) }} /></label>
      <label>Assumed penalty per unmet unit<input type="number" min="0" max="100000" step=".01" value={penalty}
        onChange={event => { reset(); setPenalty(event.target.value) }} /></label>
      <label>Stockout forecast days<input required type="number" min="7" max="60" step="1" value={horizon}
        onChange={event => { reset(); setHorizon(event.target.value) }} /></label>
      <label><span><input className="ins-finance-check" type="checkbox" checked={matched}
        onChange={event => { reset(); setMatched(event.target.checked) }} /> Recorded prices use this currency</span></label>
      <button className="button" type="submit" disabled={loading}>Review financial evidence</button>
    </form>
    {loading && <p className="da-panel-note" role="status">Calculating financial evidence…</p>}
    {error && <p className="da-panel-note" role="alert">{error}</p>}
    {report && <>
      <p className="da-panel-note">{report.start} to {report.end} · {report.observed_sales_days}/{report.period_days} observed sales days ·
        {' '}{report.inventory_days}/{report.period_days} consistent stock counts.</p>
      <p className="da-panel-note">{report.acquisition ? <>{report.acquisition.start} to {report.acquisition.end} · Posted purchase cost net of credits: {formatCurrency(Number(report.acquisition.net_purchase_cost), report.currency)} before tax, across {report.acquisition.documents} documents and {report.acquisition.net_units} net units. Credited units: {report.acquisition.credited_units}. Net tax: {report.acquisition.net_tax}. Net discount: {report.acquisition.net_discount}.</> : 'No recent posted acquisition costs for this scope and currency.'}</p>
      {report.valuation_period && <p className="da-panel-note">Valuation estimate uses net invoice costs posted from {report.valuation_period.start} to {report.valuation_period.end}.</p>}
      <div className="table-scroll da-table ins-table" tabIndex={0} role="region" aria-label="Financial metrics">
        <table><thead><tr><th scope="col">Metric</th><th scope="col">Value</th><th scope="col">Evidence</th></tr></thead>
          <tbody>{metrics.map(([key, label, source]) => {
            const value = report[key]
            const formatted = value === null ? 'Unavailable' : key === 'gross_margin_rate' ? percent(value) :
              key === 'turnover' || key === 'gmroi' ? units(value) + '×' :
                key === 'recorded_revenue' && !report.currency_matched ? amount(value) + ' · dataset currency unverified' : formatCurrency(value, report.currency)
            return <tr key={key}><th scope="row">{label}</th><td>{formatted}</td><td>{source.replace('entered purchase quote', report.valuation_source === 'net_historical_invoice_average' ? 'historical net invoice average' : 'entered purchase quote').replace('quote-based cost of goods sold', 'estimated cost of goods sold')}</td></tr>
          })}</tbody></table>
      </div>
      <p className="da-panel-note">{report.forecast_unmet_units === null ? 'Unmet demand unavailable' :
        units(report.forecast_unmet_units) + ' forecast unmet units'} over {report.forecast_days} days, with confirmed inbound and no new order. {report.forecast_note}</p>
      {report.warnings.map(warning => <p className="da-panel-note" key={warning}>{warning}</p>)}
    </>}
  </details>
}
