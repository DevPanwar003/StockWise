import { useState, type ReactNode } from 'react'
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { amount, compact, dayLabel, display, monthLabel, units, type Grain, type Group, type Point, type Report } from './api'

export const grains = [{ value: 'day', label: 'Daily' }, { value: 'week', label: 'Weekly' }, { value: 'month', label: 'Monthly' }] as const

export function Panel({ id, title, subtitle, action, children }: {
  id: string; title: string; subtitle?: string; action?: ReactNode; children: ReactNode
}) {
  return <section className="panel da-panel" aria-labelledby={id}>
    <div className="panel-head"><div><h2 id={id}>{title}</h2>{subtitle && <p>{subtitle}</p>}</div>{action}</div>
    {children}
  </section>
}

const tooltip = { background: 'var(--surface)', border: '1px solid var(--border)', borderRadius: 8 }
const dimensions = { width: 360, height: 220 }

export function Trend({ report, grain, priceMapped, setGrain, setOlder, inspect }: {
  report: Report; grain: Grain; priceMapped: boolean;
  setGrain: (next: Grain) => void; setOlder: (next: number) => void; inspect: (point: Point) => void
}) {
  const [metric, setMetric] = useState<'units' | 'revenue'>('units')
  const trend = report.trend
  const metricKey = priceMapped ? metric : 'units'
  const label = metricKey === 'units' ? 'Units' : 'Revenue'
  const format = metricKey === 'units' ? units : amount
  const hasValues = trend.points.some(point => point[metricKey] !== null)
  return <Panel id="da-trend" title="Sales trend" subtitle="Calendar periods with no matching values are left blank." action={
    <div className="da-trend-controls">
      <label><span className="sr-only">Trend interval</span>
        <select value={grain} onChange={event => {
          const next = grains.find(item => item.value === event.target.value)
          if (next) setGrain(next.value)
        }}>{grains.map(item => <option key={item.value} value={item.value}>{item.label}</option>)}</select>
      </label>
      {priceMapped && <label><span className="sr-only">Trend metric</span>
        <select value={metricKey} onChange={event => setMetric(event.target.value === 'revenue' ? 'revenue' : 'units')}>
          <option value="units">Units</option><option value="revenue">Revenue</option>
        </select>
      </label>}
    </div>
  }>
    {hasValues ? <div className="da-chart" aria-label={`${label} over time`}>
      <ResponsiveContainer width="100%" height="100%" initialDimension={dimensions}>
        <LineChart data={trend.points} accessibilityLayer margin={{ top: 10, right: 19, bottom: 1, left: 0 }}>
          <CartesianGrid vertical={false} stroke="var(--border)" strokeDasharray="4 5" />
          <XAxis dataKey="period" stroke="var(--muted)" minTickGap={24} tick={{ fontSize: 11 }}
            tickFormatter={value => grain === 'month' ? value.slice(0, 7) : value.slice(5)} />
          <YAxis width={58} stroke="var(--muted)" tick={{ fontSize: 11 }} tickFormatter={compact} />
          <Tooltip labelFormatter={value => dayLabel(String(value))} formatter={value => format(Number(value))}
            contentStyle={tooltip} labelStyle={{ color: 'var(--text)' }} />
          <Line name={label} dataKey={metricKey} stroke="var(--accent)" strokeWidth={2} dot={{ r: 2 }}
            activeDot={{ r: 5 }} connectNulls={false} isAnimationActive={false} />
        </LineChart>
      </ResponsiveContainer>
    </div> : <p className="da-panel-note">This page of the timeline has no observed {label.toLowerCase()} values.</p>}
    {trend.pages > 1 && <div className="da-pager">
      <button className="button" type="button" disabled={trend.older + 1 >= trend.pages} onClick={() => setOlder(trend.older + 1)}>Older periods</button>
      <span>Page {trend.older + 1} of {trend.pages} · newest first</span>
      <button className="button" type="button" disabled={!trend.older} onClick={() => setOlder(trend.older - 1)}>Newer periods</button>
    </div>}
    <details className="da-table-details">
      <summary>Inspect trend data</summary>
      <div className="table-scroll da-table" role="region" aria-label="Trend data" tabIndex={0}>
        <table><thead><tr><th scope="col">Selected period</th><th scope="col">Days observed</th><th scope="col">Units</th>
          {priceMapped && <th scope="col">Revenue</th>}<th scope="col">Source</th></tr></thead>
          <tbody>{trend.points.map(point => <tr key={point.period}>
            <th scope="row">{point.start}{point.end !== point.start && ` to ${point.end}`}</th><td>{units(point.observed_days)}</td>
            <td>{display(point.units)}</td>{priceMapped && <td>{display(point.revenue, amount)}</td>}
            <td>{point.records > 0 && <button type="button" className="da-text-button" onClick={() => inspect(point)}
              aria-label={`Inspect records from ${point.start}`}>Inspect records</button>}</td>
          </tr>)}</tbody>
        </table>
      </div>
    </details>
  </Panel>
}

function Bars({ values, valueName, format = units, label }: {
  values: { label: string; value: number | null; detail?: string }[];
  valueName: string; format?: (value: number) => string; label: string;
}) {
  if (!values.some(item => item.value !== null)) return <p className="da-panel-note">No observations to chart.</p>
  return <div className="da-chart da-chart-compact" aria-label={label}>
    <ResponsiveContainer width="100%" height="100%" initialDimension={dimensions}>
      <BarChart data={values} accessibilityLayer margin={{ top: 8, right: 14, left: 0, bottom: 0 }}>
        <CartesianGrid vertical={false} stroke="var(--border)" strokeDasharray="4 5" />
        <XAxis dataKey="label" stroke="var(--muted)" tick={{ fontSize: 11 }} minTickGap={12} />
        <YAxis stroke="var(--muted)" width={53} tick={{ fontSize: 11 }} tickFormatter={compact} />
        <Tooltip formatter={value => format(Number(value))}
          labelFormatter={(value, payload) => payload[0]?.payload?.detail ?? value}
          contentStyle={tooltip} labelStyle={{ color: 'var(--text)' }} />
        <Bar name={valueName} dataKey="value" fill="var(--accent)" maxBarSize={30} radius={[3, 3, 0, 0]} isAnimationActive={false} />
      </BarChart>
    </ResponsiveContainer>
  </div>
}

export function DemandPatterns({ report }: { report: Report }) {
  const bins = report.distribution.map(bin => ({
    label: compact(bin.lower), range: bin.lower === bin.upper ? units(bin.lower) : `${units(bin.lower)} to ${units(bin.upper)}`, count: bin.days,
  }))
  const monthValues = report.seasonality.map(row => ({
    label: monthLabel(row.month), value: row.average, detail: `${monthLabel(row.month)} · ${row.year_months} observed year-month(s)`,
  }))
  return <>
    <Panel id="da-distribution" title="Sales distribution" subtitle="Observed days grouped by total units sold.">
      <Bars values={bins.map(bin => ({ label: bin.label, value: bin.count, detail: `${bin.range} units` }))}
        valueName="Observed days" label="Distribution of daily units" />
      <details className="da-table-details"><summary>Inspect sales bins</summary>
        <div className="table-scroll da-table" role="region" aria-label="Sales distribution data" tabIndex={0}>
          <table><thead><tr><th scope="col">Units range</th><th scope="col">Observed days</th></tr></thead>
            <tbody>{bins.map((bin, index) => <tr key={index}><th scope="row">{bin.range}</th><td>{units(bin.count)}</td></tr>)}</tbody>
          </table>
        </div>
      </details>
    </Panel>
    <Panel id="da-weekdays" title="Weekdays versus weekends" subtitle="Average units per observed day. Saturday and Sunday are weekends.">
      <Bars label="Weekday and weekend averages" valueName="Average units"
        values={report.day_types.map(item => ({ label: item.name, value: item.average, detail: `${item.name} · ${item.days} observed day(s)` }))} />
      <div className="da-foot-figures">{report.day_types.map(item => <div key={item.name}>
        <strong>{item.name}</strong><span>{display(item.average)} average units · {units(item.days)} days</span>
      </div>)}</div>
    </Panel>
    <Panel id="da-seasonality" title="Seasonality" subtitle="Observed daily volume by calendar month, with equal weight per represented year-month.">
      <Bars label="Calendar month comparison" valueName="Average units" values={monthValues} />
      <details className="da-table-details"><summary>Inspect monthly coverage</summary>
        <div className="table-scroll da-table" role="region" aria-label="Calendar month data" tabIndex={0}>
          <table><thead><tr><th scope="col">Month</th><th scope="col">Year-months</th><th scope="col">Average units</th></tr></thead>
            <tbody>{report.seasonality.map(row => <tr key={row.month}><th scope="row">{monthLabel(row.month)}</th>
              <td>{units(row.year_months)}</td><td>{display(row.average)}</td></tr>)}</tbody>
          </table>
        </div>
      </details>
    </Panel>
  </>
}

export function Ranking({ id, title, subtitle, groups, priceMapped, compare, onDrill }: {
  id: string; title: string; subtitle: string; groups: Group[]; priceMapped: boolean; compare?: boolean;
  onDrill: (value: string) => void
}) {
  const label = (group: Group) => group.value ?? 'Missing value'
  const relativeMax = Math.max(1, ...groups.map(group => group.units))
  return <Panel id={id} title={title} subtitle={subtitle}>
    <div className="table-scroll da-table da-ranking" role="region" aria-label={`${title} data`} tabIndex={0}>
      <table><thead><tr><th scope="col">Name</th><th scope="col">Units</th>
        {priceMapped && <th scope="col">Revenue</th>}<th scope="col">Records</th></tr></thead>
        <tbody>{groups.map(group => <tr key={JSON.stringify(group.value)}>
          <th scope="row">
            {group.value === null ? <span>{label(group)}</span> : <button className="da-text-button" type="button"
              title={group.value} onClick={() => onDrill(group.value!)}>{label(group)}</button>}
            {compare && <meter min={0} max={relativeMax} value={group.units} aria-label={`${label(group)} units`} />}
          </th>
          <td>{units(group.units)}</td><td hidden={!priceMapped}>{display(group.revenue, amount)}</td><td>{units(group.records)}</td>
        </tr>)}</tbody>
      </table>
    </div>
  </Panel>
}

