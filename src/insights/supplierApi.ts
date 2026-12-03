export type Supplier = { id: string; code: string; name: string; archived: boolean }
export type SupplierTerm = {
  id: string; supplier_id: string; supplier_name: string; stock_code: string; supplier_sku: string; quote_revision: string
  unit: string; currency: string; unit_cost: string | null; pack_size: number
  minimum_order: number | null; max_order: number | null; lead_days: number | null; archived: boolean
}
export type Page<T> = { rows: T[]; next_offset: number | null }
export async function supplierRequest<T>(path = '', options?: RequestInit): Promise<T> {
  const response = await fetch('/api/suppliers' + path, {
    ...options, headers: options?.body ? { 'Content-Type': 'application/json' } : undefined,
  })
  const data = await response.json()
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail :
    data.detail?.[0]?.msg ?? 'Supplier request failed.')
  return data as T
}
