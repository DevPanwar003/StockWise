import { LayoutDashboard, Database, ChartNoAxesCombined, Activity, ShieldAlert, PackagePlus, Tag, SlidersHorizontal, Lightbulb, FlaskConical, FileText, Settings } from 'lucide-react'

export const routes = [
  { path: '/', name: 'Overview', icon: LayoutDashboard, group: 'Workspace', description: 'Review the retail operations dashboard.' },
  { path: '/operations', name: 'Operational History', icon: Activity, group: 'Workspace', description: 'Review operational audit evidence and decision outcomes.' },
  { path: '/decisions', name: 'Decision Center', icon: FileText, group: 'Workspace', description: 'Review and record decisions on current operational evidence.' },
  { path: '/alerts', name: 'Alert Center', icon: ShieldAlert, group: 'Workspace', description: 'Evaluate and review persistent inventory and forecasting alerts.' },
  { path: '/command-center', name: 'Business Command Center', icon: Activity, group: 'Workspace', description: 'Review current business evidence and planning exceptions.' },
  { path: '/data-center', name: 'Data Center', icon: Database, group: 'Workspace', description: 'Upload a retail CSV, review its quality, and choose the active version.' },
  { path: '/demand-analytics', name: 'Demand Analytics', icon: ChartNoAxesCombined, group: 'Workspace', description: 'Explore sales volume, product performance, and demand patterns.' },
  { path: '/forecast-studio', name: 'Forecast Studio', icon: Activity, group: 'Planning', description: 'Generate multi-day demand forecasts from trained models.' },
  { path: '/inventory-risk', name: 'Inventory Risk', icon: ShieldAlert, group: 'Planning', description: 'Assess stockout and overstock exposure using observed inventory and saved forecasts.' },
  { path: '/replenishment', name: 'Replenishment', icon: PackagePlus, group: 'Planning', description: 'Build a purchase plan from dated stock, saved forecasts, and supplier constraints.' },
  { path: '/promotion-lab', name: 'Promotion Lab', icon: Tag, group: 'Planning', description: 'Promotion impact analysis will be available in a future phase.' },
  { path: '/scenario-planner', name: 'Scenario Planner', icon: SlidersHorizontal, group: 'Planning', description: 'Compare demand, inventory, and purchase decisions under explicit assumptions.' },
  { path: '/insights', name: 'Insights', icon: Lightbulb, group: 'Intelligence', description: 'Explore business findings and explain forecasts from the active dataset.' },
  { path: '/feature-studio', name: 'Feature Engineering Studio', icon: SlidersHorizontal, group: 'Intelligence', description: 'Inspect forecasting inputs and the observations available at each cutoff.' },
  { path: '/statistical-lab', name: 'Statistical Intelligence Lab', icon: ChartNoAxesCombined, group: 'Intelligence', description: 'Compare recorded sales with explicit assumptions, effect sizes, and uncertainty.' },
  { path: '/model-lab', name: 'Model Lab', icon: FlaskConical, group: 'Intelligence', description: 'Train and compare one-day-ahead demand forecasts on the active dataset.' },
  { path: '/reports', name: 'Report Center', icon: FileText, group: 'Intelligence', description: 'Schedule and review immutable business reports.' },
  { path: '/settings', name: 'Settings', icon: Settings, group: 'Intelligence', description: 'Workspace settings will be available in a future phase.' },
] as const

export type WorkspaceRoute = (typeof routes)[number]
export type WorkspacePath = WorkspaceRoute['path']
export const plannedPaths: ReadonlySet<WorkspacePath> = new Set(['/settings', '/promotion-lab'])
export const groups = ['Workspace', 'Planning', 'Intelligence'] as const
