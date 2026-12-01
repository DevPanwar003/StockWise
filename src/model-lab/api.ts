export interface Catalog {
  dataset: { version: number; filename: string; store_mapped: boolean } | null
  runs: RunSummary[]
}

export interface RunSummary {
  id: string; dataset_version: number; product: string; store: string | null; seed: number
  pipeline_version: string; started_at: string; finished_at: string | null
  status: 'running' | 'completed' | 'failed'; selected_model: string | null; error: string | null
}

export interface Run extends RunSummary { result: Result | null }
export interface Window { start: string; end: string; observations: number }
export interface Metrics { mae: number; rmse: number; wape: number | null; bias: number; observations: number }
export interface Point { date: string; actual: number; forecast: number | null }
export type Monitoring = Record<string, { status: 'detected' | 'clear' | 'insufficient_evidence'; value: number | null; reason: string }>

export interface Model {
  monitoring?: Monitoring
  interval_evidence?: { horizon: number; daily: Record<string, (number | null)[]> }
  model: string; name: string; status: 'trained' | 'failed' | 'ineligible'; reason: string | null
  validation: Metrics | null; test: Metrics | null; test_note: string | null; training_seconds: number | null
  validation_points: Point[]; test_points: Point[]; artifact_version: string | null; config: Record<string, unknown>
}

export interface AutoSelection {
  status: 'selected' | 'uncertain' | 'fallback' | 'insufficient_evidence'
  model: string | null
  reason: string
  windows: number
  validation: Metrics | null
  profile: { pattern: string; history_days: number; missing_days: number; zero_frequency: number;
    adi: number | null; cv2: number | null; weekly_trend: number | null; seasonality_lag7: number | null } | null
}

export interface RollingBacktest {
  auto?: AutoSelection
  horizon: 7 | 14 | 30
  windows: Record<'validation' | 'test', { origin: string; start: string; end: string }[]>
  models: { model: string; name: string; validation: RollingMetrics | null; test: RollingMetrics | null;
    validation_note: string | null; test_note: string | null }[]
  recommended: string | null
}
type RollingMetrics = Metrics & { mase: number | null }

export interface Result {
  monitoring?: Monitoring
  backtest?: RollingBacktest
  configuration: {
    pipeline_version: string; seed: number; history_limit: number; features: string[]
    numpy: string; scikit_learn: string; scipy: string; xgboost: string | null
    holiday_calendar: { start: string; end: string; holidays: string[] } | null
  }
  observations: number
  windows: { train: Window; validation: Window; test: Window } | null
  models: Model[]
  recommended: string | null
}

export interface Forecast { model: string; date: string; forecast: number | null; artifact_version: string }

export async function get<T>(path: string, signal?: AbortSignal, data?: object): Promise<T> {
  const response = await fetch(`/api/models${path}`, {
    method: data ? 'POST' : 'GET', signal,
    headers: data ? { 'Content-Type': 'application/json' } : undefined, body: data ? JSON.stringify(data) : undefined,
  })
  const result = response.headers.get('content-type')?.includes('application/json') ? await response.json() : null
  if (!response.ok || !result) throw new Error(typeof result?.detail === 'string' ? result.detail : 'The model request failed. Check the API and try again.')
  return result as T
}

export const runPath = (id: string) => `/runs/${id}`

