import { loadReport, type DemandResponse } from './demand-analytics/api'
import { calendarDay, summaryUnits } from './ui/format'
import { useSession } from './SessionGate'
import { TableRegion } from './ui/TableRegion'
import { useEffect, useState, type ReactNode } from 'react'
import { Activity, ArrowUpRight, Boxes, CalendarDays, ChevronDown, ChevronRight, Database, DollarSign, FlaskConical, Package, PackagePlus, ShieldAlert, ShoppingBag, type LucideIcon } from 'lucide-react'
import { Link } from 'react-router-dom'
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { domAnimation, LazyMotion, m, useReducedMotion } from 'motion/react'
import { activity, inventory, periods, products, risks, sales, type Period } from './demo'
import type { WorkspacePath } from './routes'
import { planningLink } from './ui/planningContext'

const currency = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 0 })

function Panel({ id, title, subtitle, action, children }: { id: string; title: string; subtitle?: string; action?: ReactNode; children: ReactNode }) {
  return <section className="panel" aria-labelledby={id}>
    <div className="panel-head"><div><h2 id={id}>{title}</h2>{subtitle && <p>{subtitle}</p>}</div>{action}</div>
    {children}
  </section>
}

function Kpi({ title, value, detail, change, icon: Icon, tone }: { title: string; value: string; detail: string; change?: string; icon: LucideIcon; tone: string }) {
  return <article className="panel kpi">
    <div className="kpi-head"><h2>{title}</h2><span className={`metric-icon ${tone}`}><Icon size={18} aria-hidden /></span></div>
    <strong className="kpi-value">{value}</strong>
    <div className="kpi-note">{change && <span className="delta"><ArrowUpRight size={13} aria-hidden />{change}</span>}{detail}</div>
  </article>
}

const quickActions = [
  { title: 'Explore Data Center', detail: 'Dataset workspace', to: '/data-center', icon: Database },
  { title: 'Open Forecast Studio', detail: 'Demand planning workspace', to: '/forecast-studio', icon: Activity },
  { title: 'View Replenishment', detail: 'Stock planning workspace', to: '/replenishment', icon: PackagePlus },
] as const satisfies readonly { title: string; detail: string; to: WorkspacePath; icon: LucideIcon }[]

type DailyAdvice = {
  dataset: { version: number } | null
  limited?: boolean
  series: number
  limit: number
  recommendations?: { product: string; store: string | null; urgency: string; quality: string; title: string; action: string; module: string }[]
  rows?: { product: string; store: string | null; stock_source: string }[]
  pending_decisions?: number
}

function TodayActions({ version, workspace }: { version: number; workspace: string }) {
  const { can } = useSession()
  const [report, setReport] = useState<DailyAdvice>()
  const [error, setError] = useState(false)

  useEffect(() => {
    const controller = new AbortController()
    async function load() {
      const response = await fetch('/api/command-center', { method: 'POST', signal: controller.signal,
        headers: { 'Content-Type': 'application/json' }, body: '{}' })
      if (!response.ok) throw Error('Planning evidence unavailable')
      const data: DailyAdvice = await response.json()
      if (data.dataset?.version !== version) throw Error('Active dataset changed')
      if (!controller.signal.aborted) setReport(data)
    }
    void load().catch(() => { if (!controller.signal.aborted) setError(true) })
    return () => controller.abort()
  }, [version])

  const advice = report?.recommendations?.slice(0, 3) ?? []
  return <Panel id="today-actions" title="What should I do today?" subtitle="Highest-priority recommendations from your active workspace.">
    {error ? <p role="alert">Planning evidence could not be loaded. Refresh the overview or check Command Center.</p>
      : !report ? <p role="status">Checking current planning evidence…</p>
      : report.limited ? <p>{summaryUnits(report.series)} product-store series are active. Narrow the scope in Command Center to review up to {summaryUnits(report.limit)} at a time.</p>
      : !advice.length ? <p>No recommendations are available. Check sales, stock and saved forecasts in Command Center.</p>
      : <ol className="workflow-timeline">{advice.map(item => {
        const target = item.module === 'replenishment' && !can('plan') ? 'inventory-risk'
          : item.module === 'model-lab' ? 'forecast-studio' : item.module
        const scoped = ['replenishment', 'inventory-risk', 'forecast-studio'].includes(target)
        const destination = scoped ? planningLink('/' + target, workspace, { version, product: item.product, store: item.store }) : '/' + target
        const simulated = report.rows?.some(row => row.product === item.product && row.store === item.store && row.stock_source === 'simulated')
        return <li key={JSON.stringify([item.product, item.store])}>
          <strong>{item.title}</strong> · {item.product} / {item.store ?? 'No store'} · {item.urgency} priority
          <p>{item.action}</p><p>Evidence: {item.quality}{simulated ? ' · Simulated stock; confirm actual quantities before buying.' : ''}</p>
          <Link className="da-text-button" to={destination}>Review {target.replaceAll('-', ' ')}</Link>
        </li>
      })}</ol>}
    {!!report?.pending_decisions && <p><Link to="/decisions">Review {summaryUnits(report.pending_decisions)} pending decisions</Link></p>}
    <Link to="/command-center">Review all planning evidence</Link>
  </Panel>
}

function SalesTrend({ period }: { period: Period }) {
  const sample = sales[period]
  const shortPeriod = period === '7 days'
  return <Panel id="sales-trend" title="Sales trend" subtitle="Sample revenue by period" action={<div className="legend"><span><i /> Selected</span><span><i /> Previous</span></div>}>
    <div className="chart" aria-label="Sample sales revenue chart">
      <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 500, height: 224 }}>
        <AreaChart data={sample.points} margin={{ left: 0, top: 12, right: 18, bottom: 0 }} accessibilityLayer>
          <CartesianGrid vertical={false} stroke="var(--border)" strokeDasharray="4 5" />
          <XAxis dataKey="day" stroke="var(--muted)" axisLine={false} tickLine={false} tickMargin={10} minTickGap={22} tick={{ fontSize: 11 }} />
          <YAxis stroke="var(--muted)" width={50} axisLine={false} tickLine={false} tick={{ fontSize: 11 }} domain={shortPeriod ? [0, 6000] : [0, 20000]} ticks={shortPeriod ? [0, 1500, 3000, 4500, 6000] : [0, 5000, 10000, 15000, 20000]} tickFormatter={value => currency.format(value)} />
          <Tooltip formatter={value => currency.format(Number(value))} contentStyle={{ background: 'var(--surface)', border: '1px solid var(--border)', borderRadius: 10 }} labelStyle={{ color: 'var(--text)' }} />
          <Area type="monotone" name="Previous period" dataKey="prior" stroke="var(--chart-prior)" strokeWidth={2} strokeDasharray="5 5" fill="none" isAnimationActive={false} />
          <Area type="monotone" name="Selected period" dataKey="current" stroke="var(--accent)" strokeWidth={2.5} fill="var(--chart-fill)" activeDot={{ r: 4 }} isAnimationActive={false} />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  </Panel>
}

export default function Overview() {
  const [period, setPeriod] = useState<Period>('30 days')
  const sample = sales[period]
  const reduceMotion = useReducedMotion()
  const { can, tenant, demo } = useSession()
  const [revision, setRevision] = useState(0)
  const [workspace, setWorkspace] = useState<{ data?: DemandResponse; error?: string }>({})
  useEffect(() => {
    const controller = new AbortController()
    setWorkspace({})
    void loadReport({}, 'month', 0, controller.signal)
      .then(data => { if (!controller.signal.aborted) setWorkspace({ data }) })
      .catch(error => { if (!controller.signal.aborted) setWorkspace({ error: error.message }) })
    return () => controller.abort()
  }, [revision, tenant])

  const { data, error } = workspace
  if (!data || data.dataset) {
    const report = data?.report
    return <div className="overview">
      <header className="overview-head"><div><h1>Overview</h1><p>Active workspace sales and planning.</p></div></header>
      {!data && (error
        ? <div className="panel cc-card"><p role="alert">{error}</p><button className="button" onClick={() => setRevision(value => value + 1)}>Retry workspace summary</button></div>
        : <p role="status">Loading workspace sales…</p>)}
      {data?.dataset && <div className="dataset-status"><Database size={17} aria-hidden /><strong>Active dataset v{data.dataset.version}</strong>
        <span>{data.dataset.filename}</span><Link to="/command-center">Open Command Center <ChevronRight size={15} aria-hidden /></Link></div>}
      {data?.dataset && !report && <p role="status">The active dataset has no sales summary available.</p>}
      {report && <>
        <p>{calendarDay(report.start)} – {calendarDay(report.end)} · Validated sales records</p>
        <div className="kpi-grid">
          <Kpi title="Units sold" value={summaryUnits(report.summary.units)} detail="Recorded sales volume" icon={ShoppingBag} tone="blue" />
          <Kpi title="Products sold" value={summaryUnits(report.summary.distinct_products)} detail="Distinct product IDs" icon={Boxes} tone="violet" />
          <Kpi title="Sales records" value={summaryUnits(report.summary.records)} detail="Included in this summary" icon={Database} tone="good" />
        </div>
        {data?.dataset && <TodayActions key={JSON.stringify([tenant, data.dataset.version])} version={data.dataset.version} workspace={demo ? 'demo' : tenant} />}
        <Panel id="workspace-actions" title="Continue planning">
          <p className="da-panel-note">Confirm the source sales currency in Command Center to view recorded revenue.</p>
          <div className="quick-links">{quickActions.filter(({ to }) =>
            to === '/data-center' ? can('data') : to === '/replenishment' ? can('plan') : true
          ).map(({ title, to, icon: Icon }) =>
            <Link key={to} to={to}><span className="row-icon good"><Icon size={16} aria-hidden /></span><strong>{title}</strong><ChevronRight size={16} aria-hidden /></Link>)}</div>
        </Panel>
      </>}
    </div>
  }
  return <LazyMotion features={domAnimation}><m.div className="overview" initial={reduceMotion ? false : { opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.18 }}>
    <div className="overview-head">
      <div><h1>Overview</h1><p>Illustrative sales and inventory dashboard.</p></div>
      <div className="overview-controls"><CalendarDays size={16} aria-hidden /><div className="period-control">
        <select aria-label="Sales period" value={period} onChange={event => {
          const next = periods.find(option => option === event.target.value)
          if (next) setPeriod(next)
        }}>{periods.map(option => <option key={option} value={option}>Last {option}</option>)}</select>
        <ChevronDown className="select-chevron" size={15} aria-hidden />
      </div><span className="period-date">{sample.range}</span></div>
    </div>

    <div className="dataset-status"><FlaskConical size={17} aria-hidden /><strong>Demo dataset</strong><span>No active dataset. The figures below are illustrative USD sample data from June 2025.</span><Link to="/command-center">Open Command Center <ChevronRight size={15} aria-hidden /></Link></div>

    <div className="kpi-grid">
      <Kpi title="Sales revenue" value={sample.revenue} change={sample.changes[0]} detail="vs. previous period" icon={DollarSign} tone="good" />
      <Kpi title="Units sold" value={sample.units} change={sample.changes[1]} detail="vs. previous period" icon={ShoppingBag} tone="blue" />
      <Kpi title="Tracked SKUs" value="240" detail="Inventory snapshot · Jun 30" icon={Boxes} tone="violet" />
      <Kpi title="At-risk SKUs" value="18" detail="Low stock · Jun 30" icon={ShieldAlert} tone="warning" />
    </div>

    <div className="dashboard-grid">
      <SalesTrend period={period} />
      <Panel id="inventory-health" title="Inventory health" subtitle="240 sample SKUs · Jun 30">
        <div className="inventory-meter" aria-hidden>{inventory.map(item => <span className={item.tone} key={item.label} style={{ width: item.share }} />)}</div>
        <ul className="inventory-list">{inventory.map(item => <li key={item.label}><i className={item.tone} aria-hidden /><span>{item.label}</span><strong>{item.count}</strong><small>{item.share}</small></li>)}</ul>
      </Panel>
      <Panel id="top-products" title="Top-selling products" subtitle="Ranked by sample units sold · Jun 1–30">
        <TableRegion label="Top-selling products table">
          <table><thead><tr><th scope="col">Product</th><th scope="col">Category</th><th scope="col">Units</th><th scope="col">Revenue</th></tr></thead>
            <tbody>{products.map(product => <tr key={product.sku}><td><strong>{product.name}</strong><small>{product.sku}</small></td><td>{product.category}</td><td>{product.units}</td><td>{product.revenue}</td></tr>)}</tbody></table>
        </TableRegion>
      </Panel>
      <Panel id="stockout-risk" title="Stockout risk" subtitle="3 of 18 sample at-risk SKUs · Jun 30">
        <ul className="detail-list risk-list">{risks.map(risk => <li key={risk.sku}><span className="row-icon warning"><Package size={16} aria-hidden /></span><div><strong>{risk.name}</strong><small>{risk.stock} · {risk.sku}</small></div><span className={`severity ${risk.severity === 'High' ? 'high' : 'warning'}`}>{risk.severity}</span></li>)}</ul>
        <Link className="panel-link" to="/inventory-risk">View Inventory Risk <ChevronRight size={15} aria-hidden /></Link>
      </Panel>
      <Panel id="recent-activity" title="Recent activity" subtitle="Sample workspace history">
        <ul className="detail-list">{activity.map(item => {
          const Icon = item.kind === 'dataset' ? Database : item.kind === 'inventory' ? Boxes : ShoppingBag
          return <li key={item.title}><span className="row-icon blue"><Icon size={16} aria-hidden /></span><div><strong>{item.title}</strong><small>{item.detail}</small></div><small className="activity-date">{item.date}</small></li>
        })}</ul>
      </Panel>
      <Panel id="quick-actions" title="Quick actions">
        <div className="quick-links">{quickActions.map(({ title, detail, to, icon: Icon }) =>
          <Link key={to} to={to}><span className="row-icon good"><Icon size={16} aria-hidden /></span><span><strong>{title}</strong><small>{detail}</small></span><ChevronRight size={16} aria-hidden /></Link>)}</div>
      </Panel>
    </div>
  </m.div></LazyMotion>
}
