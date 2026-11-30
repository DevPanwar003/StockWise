export type Dimension = 'store' | 'product' | 'category'
export type Grain = 'day' | 'week' | 'month'

export interface Filters {
  start?: string
  end?: string
  store?: string
  product?: string
  category?: string
}

export interface Dataset {
  filename: string
  version: number
  date_min: string
  date_max: string
  price_mapped: boolean
  store_mapped: boolean
  category_mapped: boolean
  excluded: number
}

export interface Totals {
  units: number
  revenue: number | null
  records: number
  priced_records: number
}

export interface Point extends Omit<Totals, 'units'> {
  units: number | null
  observed_days: number
  period: string
  start: string
  end: string
}

export interface Group extends Totals { value: string | null }

export interface Report {
  start: string
  end: string
  summary: Totals & {
    observed_days: number
    missing_days: number
    distinct_products: number
    mean: number | null
    deviation: number | null
    cv: number | null
  }
  trend: { points: Point[]; pages: number; older: number }
  top_products: Group[]
  low_products: Group[]
  stores: Group[]
  categories: Group[]
  distribution: { lower: number; upper: number; days: number }[]
  day_types: { name: string; days: number; average: number | null }[]
  seasonality: { month: number; average: number | null; year_months: number }[]
  outliers: {
    lower: number | null; upper: number | null; count: number
    examples: { date: string; units: number; direction: 'High' | 'Low' }[]
  }
  insights: { title: string; detail: string }[]
}

export interface DemandResponse { dataset: Dataset | null; report: Report | null }
export interface Options { values: string[]; next_offset: number | null }
export interface Records {
  total: number
  rows: {
    record: number; date: string; product: string; units: number; price: number | null;
    store: string | null; category: string | null; revenue: number | null
  }[]
}

async function request<T>(suffix: string, body: object, signal?: AbortSignal): Promise<T> {
  const response = await fetch(`/api/analytics/demand${suffix}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal,
  })
  if (!response.headers.get('content-type')?.includes('application/json')) {
    throw new Error('Analytics is unavailable. Check that the API is running.')
  }
  const result = await response.json()
  if (!response.ok) {
    const detail = result.detail
    throw new Error(typeof detail === 'string' ? detail : 'Analytics could not use these filters. Check the selected dates and try again.')
  }
  return result as T
}

export const loadReport = (filters: Filters, grain: Grain, older: number, signal: AbortSignal) =>
  request<DemandResponse>('', { ...filters, grain, older }, signal)

export const loadOptions = (filters: Filters, version: number, dimension: Dimension, query: string, offset: number, signal: AbortSignal) =>
  request<Options>('/options', { ...filters, version, dimension, query, offset }, signal)

export const loadRecords = (filters: Filters, version: number, offset: number, start: string | undefined, end: string | undefined, signal: AbortSignal) =>
  request<Records>('/records', { ...filters, version, offset, start_for_rows: start, end_for_rows: end }, signal)

export const units = (value: number) => value.toLocaleString(undefined, { maximumFractionDigits: 6 })
export const amount = (value: number) => value.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })
export const percent = (value: number) => value.toLocaleString(undefined, { style: 'percent', maximumFractionDigits: 1 })
export const compact = (value: number) => value.toLocaleString(undefined, { notation: 'compact', maximumFractionDigits: 1 })
export const display = (value: number | null, format = units) => value === null ? '—' : format(value)

export function dayLabel(day: string) {
  return new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' })
    .format(new Date(`${day}T00:00:00Z`))
}

export function monthLabel(month: number) {
  return new Intl.DateTimeFormat(undefined, { month: 'short', timeZone: 'UTC' }).format(new Date(Date.UTC(2020, month - 1, 1)))
}

