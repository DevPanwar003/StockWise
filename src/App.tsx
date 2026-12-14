import { Component, lazy, Suspense, useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { Link, NavLink, Route, Routes, useLocation } from 'react-router-dom'
import { ArrowLeft, Boxes, ChevronDown, ChevronRight, CircleHelp, Database, LogOut, Menu, Moon, PanelLeftClose, PanelLeftOpen, Search, Sun, X } from 'lucide-react'
import { useReadOnly } from './capabilities'
import { PageState } from './ui/PageState'
import { useSession } from './SessionGate'
import { savePreferences, usePreferences } from './ui/preferences'
import { groups, routes, type WorkspaceRoute } from './routes'

const DataCenter = lazy(() => import('./data-center/DataCenter'))
const ScenarioPlanner = lazy(() => import('./scenarios/ScenarioPlanner'))
const Insights = lazy(() => import('./insights/Insights'))
const Replenishment = lazy(() => import('./replenishment/Replenishment'))
const InventoryRisk = lazy(() => import('./inventory-risk/InventoryRisk'))
const ForecastStudio = lazy(() => import('./forecast-studio/ForecastStudio'))
const ModelLab = lazy(() => import('./model-lab/ModelLab'))
const FeatureStudio = lazy(() => import('./feature-studio/FeatureStudio'))
const Settings = lazy(() => import('./Settings'))
const StatisticalLab = lazy(() => import('./statistical-lab/StatisticalLab'))
const DemandAnalytics = lazy(() => import('./demand-analytics/DemandAnalytics'))
const DecisionCenter = lazy(() => import('./DecisionCenter'))
const OperationalHistory = lazy(() => import('./OperationalHistory'))
const ReportCenter = lazy(() => import('./ReportCenter'))
const AlertCenter = lazy(() => import('./AlertCenter'))
const CommandCenter = lazy(() => import('./CommandCenter'))
const Overview = lazy(() => import('./Overview'))

class PageBoundary extends Component<{ children: ReactNode; name: string }, { failed: boolean }> {
  state = { failed: false }

  static getDerivedStateFromError() { return { failed: true } }

  render() {
    if (this.state.failed) return <PageState title={this.props.name + ' could not load'} kind="error">
      <button className="button" onClick={() => window.location.reload()}>Reload page</button>
    </PageState>
    return this.props.children
  }
}

const nextSteps: Record<string, [string, string][]> = {
  '/settings': [['/data-center#business-imports', 'Import business data']],
  '/data-center': [['/settings', 'Check readiness after activating sales and stock'], ['/forecast-studio', 'Forecast demand from active sales']],
  '/promotion-lab': [['/scenario-planner', 'Simulate promotion assumptions']],
  '/forecast-studio': [['/data-center', 'Check sales coverage if a forecast is unavailable'], ['/inventory-risk', 'Use a saved forecast to review stock risk']],
  '/inventory-risk': [['/data-center', 'Reconcile missing, stale or conflicting stock'], ['/replenishment', 'Check supplier terms before planning purchases']],
  '/replenishment': [['/decisions#decision-proposal', 'Request a decision review'], ['/replenishment#rp-orders', 'Orders, receipts and invoices'], ['/reports', 'Review reports']],
  '/decisions': [['/replenishment#rp-orders', 'Open purchase orders'], ['/operations', 'Review recorded outcomes']],
  '/reports': [['/command-center', 'Check sales coverage and missing evidence before reporting'], ['/operations', 'Review recorded outcomes']],
}

function routeVisible(path: string, can: (permission: string) => boolean) {
  if (path === '/data-center') return can('data')
  if (path === '/replenishment' || path === '/scenario-planner') return can('plan')
  return true
}

function Navigation({ onNavigate, compact = false }: { onNavigate?: () => void; compact?: boolean }) {
  const id = useId()
  const { can } = useSession()
  const { pathname } = useLocation()
  const [closed, setClosed] = useState<ReadonlySet<string>>(() => new Set())
  useEffect(() => {
    const group = routes.find(route => route.path === pathname)?.group
    if (group) setClosed(previous => new Set([...previous].filter(item => item !== group)))
  }, [pathname])

  return <nav aria-label="Main navigation" className="navigation">
    {groups.map(group => {
      const expanded = compact || !closed.has(group)
      const groupId = id + group
      return <div className="nav-group" key={group}>
        {!compact && <button className="group-label" aria-expanded={expanded} aria-controls={groupId} onClick={() => {
          setClosed(current => {
            const next = new Set(current)
            if (next.has(group)) next.delete(group)
            else next.add(group)
            return next
          })
        }}>{group}<ChevronDown size={14} aria-hidden /></button>}
        <div id={groupId} hidden={!expanded}>
          {routes.filter(route => route.group === group && routeVisible(route.path, can)).map(({ path, name, icon: Icon }) =>
            <NavLink key={path} end={path === '/'} to={path} onClick={onNavigate} className="nav-link"
              title={name}>
              <Icon size={17} aria-hidden /><span>{name}</span>
            </NavLink>)}
        </div>
      </div>
    })}
  </nav>
}

function Brand({ onNavigate }: { onNavigate?: () => void }) {
  return <Link to="/" onClick={onNavigate} className="brand" aria-label="StockWise Intelligence home">
    <span className="brand-icon"><Boxes size={22} aria-hidden /></span>
    <span className="brand-text">StockWise<small>INTELLIGENCE</small></span>
  </Link>
}

function WorkspaceBadge({ name }: { name: string }) {
  return <div className="workspace-badge"><span className="workspace-icon"><Database size={16} aria-hidden /></span>
    <span className="workspace-text"><strong title={name}>{name}</strong><small>StockWise Intelligence</small></span>
  </div>
}

function EmptyPage({ route }: { route?: WorkspaceRoute }) {
  const Icon = route?.icon ?? CircleHelp
  return <><h1>{route?.name ?? 'Page not found'}</h1>
    <PageState title={route ? 'Planned workspace' : 'This page could not be found'} icon={<Icon size={26} aria-hidden />}>
      <p>{route?.description ?? 'Choose a workspace page from the navigation.'}</p>
      <Link className="button" to="/"><ArrowLeft size={16} /> Back to Overview</Link>
    </PageState></>
}

function LoadingOverview() {
  return <div role="status" aria-label="Loading workspace" className="loading">
    <div className="skeleton skeleton-heading" />
    <div className="kpi-grid">{Array.from({ length: 4 }, (_, i) => <div className="skeleton skeleton-kpi" key={i} />)}</div>
    <div className="skeleton skeleton-chart" />
  </div>
}

export function App() {
  const readOnly = useReadOnly()
  const { pathname, hash } = useLocation()
  useEffect(() => {
    if (!hash) return
    const target = () => document.getElementById(hash.slice(1))
    const scroll = () => target()?.scrollIntoView({ block: 'start' })
    if (target()) { scroll(); return }
    const observer = new MutationObserver(() => {
      if (target()) { observer.disconnect(); scroll() }
    })
    observer.observe(document.getElementById('main-content') ?? document.body, { childList: true, subtree: true })
    const timeout = window.setTimeout(() => observer.disconnect(), 5000)
    return () => { observer.disconnect(); window.clearTimeout(timeout) }
  }, [pathname, hash])
  const route = routes.find(item => item.path === pathname.replace(/\/+$/, '') || (item.path === '/' && pathname === '/'))
  const preferences = usePreferences()
  const session = useSession()
  const { theme } = preferences
  const [collapsed, setCollapsed] = useState(false)
  const [query, setQuery] = useState('')
  const search = useRef<HTMLDialogElement>(null)
  const drawer = useRef<HTMLDialogElement>(null)
  const mobileMenu = useRef<HTMLButtonElement>(null)

  function openSearch() {
    if (search.current?.open) return
    setQuery('')
    search.current?.showModal()
    search.current?.querySelector("input")?.focus()
  }

  useEffect(() => {
    document.title = `${route?.name ?? 'Page not found'} | StockWise Intelligence`
  }, [route])

  useEffect(() => {
    const toggleSearch = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k' && !drawer.current?.open) {
        event.preventDefault()
        openSearch()
      }
    }
    const desktop = window.matchMedia('(min-width: 801px)')
    const closeDrawer = () => { if (desktop.matches) drawer.current?.close() }
    document.addEventListener('keydown', toggleSearch)
    desktop.addEventListener('change', closeDrawer)
    return () => {
      document.removeEventListener('keydown', toggleSearch)
      desktop.removeEventListener('change', closeDrawer)
    }
  }, [])

  function toggleTheme() {
    savePreferences({ ...preferences, theme: theme === 'dark' ? 'light' : 'dark' })
  }

  const handoffs = route && routeVisible(route.path, session.can)
    ? (nextSteps[route.path] ?? []).filter(([path]) => routeVisible(path.split('#')[0], session.can)) : []
  const results = routes.filter(item => routeVisible(item.path, session.can) && item.name.toLowerCase().includes(query.trim().toLowerCase()))
  return <div className={collapsed ? 'shell collapsed' : 'shell'}>
    <a href="#main-content" className="skip-link">Skip to content</a>
    <aside className="sidebar"><Brand /><Navigation compact={collapsed} /><WorkspaceBadge name={preferences.workspace} /></aside>
    <dialog ref={drawer} className="drawer" aria-label="Workspace navigation" onClose={() => mobileMenu.current?.focus()}>
      <div className="drawer-head"><Brand onNavigate={() => drawer.current?.close()} /><button className="icon-button" aria-label="Close navigation" onClick={() => drawer.current?.close()}><X size={20} /></button></div>
      <Navigation onNavigate={() => drawer.current?.close()} /><WorkspaceBadge name={preferences.workspace} />
    </dialog>
    <div className="main-frame">
      <header className="topbar">
        <button ref={mobileMenu} className="icon-button mobile-menu" aria-label="Open navigation" onClick={() => drawer.current?.showModal()}><Menu size={19} /></button>
        <button className="icon-button desktop-menu" aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'} onClick={() => setCollapsed(!collapsed)}>{collapsed ? <PanelLeftOpen size={18} /> : <PanelLeftClose size={18} />}</button>
        <nav className="breadcrumbs" aria-label="Breadcrumb"><Link to="/">Workspace</Link><ChevronRight size={14} aria-hidden /><span aria-current="page">{route?.name ?? 'Page not found'}</span></nav>
        <div className="topbar-actions">
          {session.workspaces.length > 1 && <select aria-label="Switch workspace" className="button workspace-switch"
            value={session.tenant} disabled={session.signingOut} onChange={event => void session.switchWorkspace(event.target.value)}>
            {session.workspaces.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>}
          {!session.demo && <button type="button" className="icon-button" aria-label="Sign out" title="Sign out" disabled={session.signingOut} onClick={() => void session.signOut()}><LogOut size={17} /></button>}
          <button className="search-trigger" aria-label="Search pages" onClick={openSearch}><Search size={17} /><span>Search pages</span><kbd>Ctrl K</kbd></button>
          <button className="icon-button theme-toggle" aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'} onClick={toggleTheme}>{theme === 'dark' ? <Sun size={18} /> : <Moon size={18} />}</button>
        </div>
      </header>
      <main id="main-content" tabIndex={-1}>
        {session.signOutError && <p className="demo-mode" role="alert">{session.signOutError}</p>}
        {session.demo && <p className="demo-mode"><strong>Isolated synthetic demo</strong></p>}
        {readOnly && <p className="demo-mode" role="status"><strong>Read-only demo</strong> · Explore the prepared dataset, saved models, and scenario previews.</p>}
        {handoffs.length > 0 && <nav className="demo-mode" aria-label="Workflow next steps">
          <strong>Next steps</strong>{handoffs.map(([path, label]) => <span key={path}>{' · '}<Link to={path}>{label}</Link></span>)}
        </nav>}
        {route && !routeVisible(route.path, session.can) ? <section className="panel cc-card"><h1>{route.name}</h1><p>Your workspace role cannot open this workflow.</p></section> : <Routes>
          <Route path="/" element={<PageBoundary key="overview" name="Overview"><Suspense fallback={<LoadingOverview />}><Overview /></Suspense></PageBoundary>} />
          <Route path="/data-center" element={<PageBoundary key="data-center" name="Data Center"><Suspense fallback={<div role="status" className="skeleton skeleton-chart" aria-label="Loading Data Center" />}><DataCenter /></Suspense></PageBoundary>} />
          <Route path="/demand-analytics" element={<PageBoundary key="demand-analytics" name="Demand Analytics"><Suspense fallback={<div role="status" className="skeleton skeleton-chart" aria-label="Loading Demand Analytics" />}><DemandAnalytics /></Suspense></PageBoundary>} />
          <Route path="/settings" element={<PageBoundary key="settings" name="Settings"><Suspense fallback={<LoadingOverview />}><Settings /></Suspense></PageBoundary>} />
          <Route path="/promotion-lab" element={<PageBoundary key="promotion-lab" name="Promotion Lab"><Suspense fallback={<LoadingOverview />}><StatisticalLab promotionOnly /></Suspense></PageBoundary>} />
          <Route path="/statistical-lab" element={<PageBoundary key="statistical-lab" name="Statistical Intelligence Lab"><Suspense fallback={<div role="status" className="skeleton skeleton-chart" aria-label="Loading Statistical Intelligence Lab" />}><StatisticalLab /></Suspense></PageBoundary>} />
          <Route path="/feature-studio" element={<PageBoundary key="feature-studio" name="Feature Engineering Studio"><Suspense fallback={<div role="status" className="skeleton skeleton-chart" aria-label="Loading Feature Engineering Studio" />}><FeatureStudio /></Suspense></PageBoundary>} />
          <Route path="/model-lab" element={<PageBoundary key="model-lab" name="Model Lab"><Suspense fallback={<div role="status" className="skeleton skeleton-chart" aria-label="Loading Model Lab" />}><ModelLab /></Suspense></PageBoundary>} />
          <Route path="/scenario-planner" element={<PageBoundary key="scenario-planner" name="Scenario Planner"><Suspense fallback={<div role="status" className="skeleton skeleton-chart" aria-label="Loading Scenario Planner" />}><ScenarioPlanner /></Suspense></PageBoundary>} />
          <Route path="/decisions" element={<PageBoundary key="decisions" name="Decision Center"><Suspense fallback={<LoadingOverview />}><DecisionCenter /></Suspense></PageBoundary>} />
          <Route path="/operations" element={<PageBoundary key="operations" name="Operational History"><Suspense fallback={<LoadingOverview />}><OperationalHistory /></Suspense></PageBoundary>} />
          <Route path="/reports" element={<PageBoundary key="reports" name="Report Center"><Suspense fallback={<LoadingOverview />}><ReportCenter /></Suspense></PageBoundary>} />
          <Route path="/alerts" element={<PageBoundary key="alerts" name="Alert Center"><Suspense fallback={<LoadingOverview />}><AlertCenter /></Suspense></PageBoundary>} />
          <Route path="/command-center" element={<PageBoundary key="command-center" name="Business Command Center"><Suspense fallback={<LoadingOverview />}><CommandCenter /></Suspense></PageBoundary>} />
          <Route path="/insights" element={<PageBoundary key="insights" name="Insights"><Suspense fallback={<div role="status" className="skeleton skeleton-chart" aria-label="Loading Insights" />}><Insights /></Suspense></PageBoundary>} />
          <Route path="/replenishment" element={<PageBoundary key="replenishment" name="Replenishment"><Suspense fallback={<div role="status" className="skeleton skeleton-chart" aria-label="Loading Replenishment" />}><Replenishment /></Suspense></PageBoundary>} />
          <Route path="/inventory-risk" element={<PageBoundary key="inventory-risk" name="Inventory Risk"><Suspense fallback={<div role="status" className="skeleton skeleton-chart" aria-label="Loading Inventory Risk" />}><InventoryRisk /></Suspense></PageBoundary>} />
          <Route path="/forecast-studio" element={<PageBoundary key="forecast-studio" name="Forecast Studio"><Suspense fallback={<div role="status" className="skeleton skeleton-chart" aria-label="Loading Forecast Studio" />}><ForecastStudio /></Suspense></PageBoundary>} />
          {routes.filter(item => item.path !== '/settings' && item.path !== '/promotion-lab' && item.path !== '/operations' && item.path !== '/reports' && item.path !== '/decisions' && item.path !== '/' && item.path !== '/data-center' && item.path !== '/demand-analytics' && item.path !== '/statistical-lab' && item.path !== '/feature-studio' && item.path !== '/model-lab' && item.path !== '/forecast-studio' && item.path !== '/inventory-risk' && item.path !== '/replenishment' && item.path !== '/insights' && item.path !== '/scenario-planner').map(item => <Route key={item.path} path={item.path} element={<EmptyPage route={item} />} />)}
          <Route path="*" element={<EmptyPage />} />
        </Routes>}
      </main>
    </div>
    <dialog ref={search} className="search-dialog" aria-labelledby="search-heading" onClick={event => { if (event.target === event.currentTarget) search.current?.close() }}>
      <div className="search-content">
        <div className="search-head"><Search size={20} aria-hidden /><h2 id="search-heading" className="sr-only">Search pages</h2>
          <input autoFocus value={query} onChange={event => setQuery(event.target.value)} aria-label="Find a page" placeholder="Find a page…" />
          <button className="icon-button" aria-label="Close search" onClick={() => search.current?.close()}><X size={18} /></button>
        </div>
        <div className="search-results">{results.length === 0 ? <p role="status">No matching pages.</p> : results.map(({ path, name, icon: Icon }) =>
          <Link key={path} to={path} onClick={() => search.current?.close()}><Icon size={17} aria-hidden />{name}<ChevronRight size={15} aria-hidden /></Link>)}</div>
      </div>
    </dialog>
  </div>
}
