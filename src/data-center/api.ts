export const fields = [
  { key: 'date', name: 'Date', required: true },
  { key: 'product_id', name: 'Product ID', required: true },
  { key: 'units_sold', name: 'Units sold', required: true },
  { key: 'store_id', name: 'Store ID', required: false },
  { key: 'discount', name: 'Discount (0–1)', required: false },
  { key: 'price', name: 'Price', required: false },
  { key: 'promotion', name: 'Promotion', required: false },
  { key: 'inventory', name: 'Inventory', required: false },
  { key: 'category', name: 'Category', required: false },
] as const

export type Mapping = Partial<Record<(typeof fields)[number]['key'], string>>

export interface Version {
  id: string
  version: number
  filename: string
  bytes: number
  sha256: string
  uploaded_at: string
  activated_at: string | null
  is_active: boolean
  incremental_base?: number | null
  status: 'draft' | 'reviewed' | 'confirmed'
  row_count: number | null
}

export interface Preview {
  inventory_candidates?: { column: string; confidence: number }[]
  columns: string[]
  rows: { record: number; values: string[] }[]
  suggested_mapping: Mapping
}

export interface Issue {
  code: string
  column: string | null
  severity: 'error' | 'warning'
  count: number
  examples: { record: number | null; value: string; detail: string }[]
}

export interface Report {
  row_count: number
  column_count: number
  usable_rows: number
  date_min: string | null
  date_max: string | null
  products: number
  stores: number | null
  missing: { column: string; count: number }[]
  duplicates: number
  gap_days: number
  issues: Issue[]
  distributions: { column: string; kind: 'date' | 'numeric' | 'categorical'; values: { label: string; count: number }[]; partial: boolean }[]
}

export interface Dataset extends Version {
  reused?: boolean
  preview: Preview
  mapping: Mapping | null
  report: Report | null
  report_id: string | null
}

export interface Catalog {
  active: Version | null
  versions: Version[]
  max_upload_bytes: number
  next_offset: number | null
}

function errorMessage(body: unknown): string {
  if (body && typeof body === 'object' && 'detail' in body && typeof body.detail === 'string') return body.detail
  return 'The Data Center request failed. Try again or check that the API is running.'
}

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const response = await fetch(url, options)
  const isJson = response.headers.get('content-type')?.includes('application/json')
  const body = isJson ? await response.json() : null
  if (!response.ok || !isJson) throw new Error(errorMessage(body))
  return body as T
}

function post<T>(url: string, body: object) {
  return request<T>(url, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  })
}

export const listVersions = (offset = 0, signal?: AbortSignal) => request<Catalog>(`/api/datasets?offset=${offset}`, { signal })
export const loadDataset = (id: string) => request<Dataset>(`/api/datasets/${id}`)
export const remapDataset = (id: string) => post<Dataset>(`/api/datasets/${id}/remap`, {})
export const validateDataset = (id: string, mapping: Mapping) => post<Dataset>(`/api/datasets/${id}/validate`, { mapping })
export const activateDataset = (id: string, reportId: string, acknowledge: boolean) =>
  post<Dataset>(`/api/datasets/${id}/activate`, { report_id: reportId, acknowledge_issues: acknowledge })

export function uploadCsv(file: File, onProgress: (percent: number) => void): Promise<Dataset> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', '/api/datasets')
    xhr.responseType = 'json'
    xhr.setRequestHeader('Content-Type', 'text/csv')
    xhr.setRequestHeader('X-Filename', encodeURIComponent(file.name))
    xhr.upload.onprogress = event => { if (event.lengthComputable) onProgress(Math.round(event.loaded / event.total * 100)) }
    xhr.onload = () => {
      if ((xhr.status === 200 || xhr.status === 201) && xhr.response) resolve(xhr.response as Dataset)
      else reject(new Error(errorMessage(xhr.response)))
    }
    xhr.onerror = () => reject(new Error('The upload connection failed. Check that the API is running and try again.'))
    xhr.onabort = () => reject(new Error('The upload was canceled.'))
    xhr.send(file)
  })
}


