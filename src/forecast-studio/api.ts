import type { AutoSelection, Metrics, Monitoring, Window } from '../model-lab/api'

export interface Dataset { version: number; filename: string; store_mapped: boolean; category_mapped: boolean }
export interface Model {
  run_id: string; model: string; name: string; artifact_version: string; pipeline_version: string
  trained_at: string; recommended: boolean; selected: boolean
}
export interface Choices { auto?: Record<number, Omit<AutoSelection, "model"> & { choice: Model | null }>; models: Model[]; observed_days: number; cutoff: string; minimum_training_days: number }
export interface Bounds { lower: number; upper: number }
export interface Point {
  intervals?: Record<string, Bounds>
  date: string; lead: number; forecast: number | null; lower: number | null; upper: number | null
  lags: { lag: number; value: number | null; source: 'unavailable' | 'observed' | 'predicted' }[]
  business_date: string | null; price: number | null; discount: number | null; promotion: boolean | null
}

export interface Forecast {
  dataset_version: number; product: string; store: string | null; category: string | null; cutoff: string; horizon: number
  model: Model; history: { date: string; actual: number | null }[]; points: Point[]
  summary: { total: number | null; average: number | null; change: number | null; trend: string | null; available_days: number }
  prediction_intervals?: { status: string; origin_count: number; available_days: Record<string, number>; cumulative: Record<string, Bounds>; reason: string }
  monitoring?: Monitoring
  uncertainty: { level: number | null; calibration_days: number; reason: string | null }
  performance: { validation: Metrics; test: Metrics | null; windows: { validation: Window; test: Window }; test_note: string | null }
  warnings: string[]
}

export function modelKey(model: Model) { return model.run_id + ':' + model.model }

export async function request<T>(path: string, signal: AbortSignal, body?: object): Promise<T> {
  const response = await fetch('/api/forecasts' + path, {
    signal, method: body ? 'POST' : 'GET', body: body ? JSON.stringify(body) : undefined,
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
  })
  const data = response.headers.get('content-type')?.includes('application/json') ? await response.json() : null
  if (!response.ok || !data) throw new Error(typeof data?.detail === 'string' ? data.detail : 'Forecast Studio could not complete the request.')
  return data as T
}

export function saveFile(content: string, type: string, name: string) {
  const url = URL.createObjectURL(new Blob([content], { type }))
  const link = document.createElement('a')
  link.href = url
  link.download = name
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export function exportCsv(forecast: Forecast) {
  const rows = forecast.points.map(point => [point.date, point.lead, point.forecast, point.lower, point.upper, forecast.cutoff, forecast.model.artifact_version].join(','))
  saveFile(['date,lead_day,predicted_units,lower,upper,as_of,model_version', ...rows].join('\r\n') + '\r\n',
    'text/csv;charset=utf-8', `stockwise-forecast-${forecast.cutoff}-${forecast.horizon}d.csv`)
}


