import { summaryUnits as units } from '../ui/format'
import { useRef, useState } from 'react'
import { Download } from 'lucide-react'
import { Area, CartesianGrid, ComposedChart, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { compact, dayLabel } from '../demand-analytics/api'
import { saveFile, type Forecast } from './api'

export function ForecastChart({ data }: { data: Forecast }) {
  const chart = useRef<HTMLDivElement>(null)
  const [error, setError] = useState('')
  const [showIntervals, setShowIntervals] = useState(true)
  const covered95 = data.prediction_intervals?.available_days['95'] ?? 0
  const covered80 = data.prediction_intervals?.available_days['80'] ?? 0
  const hasIntervals = Boolean(data.uncertainty.level || covered95 || covered80)
  const points = [
    ...data.history.map(row => ({ ...row, forecast: null, band: null, band80: null, band95: null })),
    ...data.points.map(row => ({ date: row.date, actual: null, forecast: row.forecast,
      band: row.lower === null || row.upper === null ? null : [row.lower, row.upper],
      band80: row.intervals?.["80"] ? [row.intervals["80"].lower, row.intervals["80"].upper] : null,
      band95: row.intervals?.["95"] ? [row.intervals["95"].lower, row.intervals["95"].upper] : null })),
  ]

  function exportChart() {
    const source = chart.current?.querySelector('svg.recharts-surface')
    if (!source) { setError('The chart has not rendered yet. Try again shortly.'); return }
    setError('')
    const svg = source.cloneNode(true) as SVGSVGElement
    const ns = 'http://www.w3.org/2000/svg'
    const style = getComputedStyle(document.documentElement)
    const theme = (name: string) => style.getPropertyValue(name).trim()
    svg.setAttribute('xmlns', ns)
    svg.setAttribute('font-family', 'system-ui, sans-serif')
    svg.setAttribute('width', String(source.getBoundingClientRect().width))
    svg.setAttribute('height', String(source.getBoundingClientRect().height))
    const title = document.createElementNS(ns, 'title')
    title.textContent = `StockWise demand forecast · ${data.model.name}`
    const description = document.createElementNS(ns, 'desc')
    description.textContent = 'Blue-gray line shows observed demand. Green line shows predicted demand. Shading indicates the interval when available.'
    const background = document.createElementNS(ns, 'rect')
    background.setAttribute('width', '100%')
    background.setAttribute('height', '100%')
    background.setAttribute('fill', theme('--surface'))
    svg.prepend(title, description, background)
    const serialized = new XMLSerializer().serializeToString(svg).replace(/var\((--[\w-]+)\)/g, (_, token: string) => theme(token))
    saveFile(serialized, 'image/svg+xml;charset=utf-8', `stockwise-forecast-${data.cutoff}.svg`)
  }

  return <section className="panel" aria-labelledby="fc-chart">
    <header className="panel-head"><div><h2 id="fc-chart">History and forecast</h2><p>Calendar gaps in recorded demand are left blank.</p></div>
      <button type="button" className="button fc-export" onClick={exportChart}><Download size={15} aria-hidden /> Export SVG</button></header>
    {error && <p className="da-panel-note" role="alert">{error}</p>}
    <div className="fc-legend"><span>Actual units</span><span>Predicted units</span>
      {showIntervals && <>{data.uncertainty.level && <span className="fc-band fc-approximate">Approximate 95%</span>}
        {covered95 > 0 && <span className="fc-band fc-band-95">Empirical 95% · {covered95} of {data.horizon} days</span>}
        {covered80 > 0 && <span className="fc-band fc-band-80">Empirical 80% · {covered80} of {data.horizon} days</span>}</>}
      {hasIntervals && <label><input type="checkbox" checked={showIntervals} onChange={event => setShowIntervals(event.target.checked)} /> Show intervals</label>}
    </div>
    {!hasIntervals && <p className="da-panel-note">No verified prediction interval is available. See model performance and uncertainty for details.</p>}
    <div className="da-chart fc-chart" ref={chart} aria-label="Historical demand and predicted demand by calendar date">
      <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 360, height: 270 }}>
        <ComposedChart data={points} accessibilityLayer margin={{ left: 0, right: 14, top: 12, bottom: 0 }}>
          <CartesianGrid vertical={false} stroke="var(--border)" strokeDasharray="4 5" />
          <XAxis dataKey="date" stroke="var(--muted)" minTickGap={22} tick={{ fontSize: 11 }} tickFormatter={value => String(value).slice(5)} />
          <YAxis width={49} stroke="var(--muted)" tick={{ fontSize: 11 }} tickFormatter={compact} />
          <Tooltip contentStyle={{ background: 'var(--surface)', border: '1px solid var(--border)' }}
            labelFormatter={value => dayLabel(String(value))}
            formatter={value => Array.isArray(value) ? value.map(item => units(Number(item))).join(' to ') : units(Number(value))} />
          <ReferenceLine x={data.cutoff} stroke="var(--muted)" strokeDasharray="4 4" />
          {showIntervals && data.uncertainty.level && <Area type="linear" dataKey="band" name="Approximate 95%" fill="var(--blue)"
            fillOpacity={.2} stroke="none" connectNulls={false} isAnimationActive={false} />}
          {showIntervals && covered95 > 0 && <Area type="linear" dataKey="band95" name="Empirical 95%" fill="var(--accent)"
            fillOpacity={.14} stroke="none" connectNulls={false} isAnimationActive={false} />}
          {showIntervals && covered80 > 0 && <Area type="linear" dataKey="band80" name="Empirical 80%" fill="var(--accent)"
            fillOpacity={.28} stroke="none" connectNulls={false} isAnimationActive={false} />}
          <Line type="linear" name="Actual" dataKey="actual" stroke="var(--chart-prior)" strokeWidth={2} dot={{ r: 1.5 }}
            connectNulls={false} isAnimationActive={false} />
          <Line type="linear" name="Predicted" dataKey="forecast" stroke="var(--accent)" strokeWidth={2.5} dot={{ r: 2 }}
            connectNulls={false} isAnimationActive={false} />
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  </section>
}
