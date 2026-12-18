import type { InventorySource } from '../InventorySourceNotice'

export interface Dataset extends InventorySource { version: number; filename: string; as_of: string }
export type QuoteReference = { term_id: string; quote_revision: string }
export type LeadQuote = QuoteReference & { product: string; store: string | null }
export type QuotedField = 'unit_cost' | 'minimum_order' | 'pack_size' | 'max_order'
export type QuoteSources = Partial<Record<QuotedField, QuoteReference>>
export interface Inputs {
  unit_cost?: string; minimum_order?: string; pack_size?: string; max_order?: string;
  importance?: string; safety_stock?: string; order_units?: string; inbound_units?: string; inbound_day?: string
}

interface OrderProjection { review_unmet_units: number; ending_stock: number; safety_stock_deficit: number | null }

export interface Row {
  product: string; store: string | null
  stock: { units: number | null; provenance: string; reason: string; source_date: string | null; source_age_days: number | null
    source_kind?: string; inbound_units?: number | null; arrival_date?: string | null;
    ledger_receipts?: { line_id: string; date: string; units: number }[] }
  inbound_source?: string | null
  inbound_note: string | null
  forecast_model: { name: string; version: string; origin: string; status: string } | null; forecast_note: string
  lead_time_demand: number | null; review_demand: number | null; lead_safety_stock: number | null
  safety_stock: number | null; buffer_note: string; reorder_point: number | null
  lead_calibration: SafetyCalibration | null; protection_calibration: SafetyCalibration | null
  target_inventory: number | null; target_at_receipt: number | null; projected_before_receipt: number | null
  prearrival_shortfall: number | null; stockout_days: number | null; needed_units: number | null
  eligible_inbound: number; review_inbound: number
  current_out_of_stock: boolean | null; first_depletion_day: number | null; first_unmet_day: number | null
  temporary_shortage: boolean | null; stock_timeline_complete: boolean
  suggested_projection: OrderProjection | null; planned_projection: OrderProjection | null
  suggested_units: number | null; estimated_suggested_cost_cents: number | null
  cost: { cents: number | null; source: 'configured' | 'selling_price_proxy' | 'unavailable'; date: string | null }
  purchase_feasibility: 'feasible' | 'not_needed' | 'needs_input' | 'supplier_restricted' | 'supplier_limited' | 'planning_limit'
  urgency: string; reason: string; priority: number | null; priority_parts: {
    lead_shortage: number; time_to_depletion: number; importance: number
  }; importance: number; planned_units: number; automatic_units: number
  manual_units: number | null; budget_shortfall_units: number | null
  projected_after_order: number | null; planned_cost_cents: number | null; edit_error: string | null; plan_status: string
}

export interface EvidenceReceipt { id: string; calculated_at: string; policy: string; components: Record<string, string>; signature: string }

export interface SafetyCalibration {
  joint_evidence?: { calibration_paths: number; holdout_paths: number;
    calibration_suppliers: { completed?: number; censored?: number }; holdout_suppliers: { completed?: number; censored?: number };
    holdout: { coverage: number; fill_rate: number | null; pairs: number } | null }
  method: 'empirical' | 'joint_empirical' | 'manual' | 'unavailable'
  horizon: number
  service_target: number | null
  units: number | null
  candidate_windows: number
  usable_blocks: number
  source: string | null
  evidence_digest: string | null
  reason: string
}

export interface Plan {
  evidence: EvidenceReceipt | null
  dataset: Dataset; matching_series: number; max_series: number; limited: boolean; rows: Row[]
  assumptions: { lead_days: number; review_days: number; service_level: number; use_price_proxy: boolean }
  summary: {
    budget_cents: number | null; known_cost_cents: number; unpriced_orders: number;
    quoted_cost_cents: number; proxy_cost_cents: number; manual_reserved_cents: number; budget_remaining_cents: number | null;
    budget_basis: 'not_set' | 'unverified' | 'estimated' | 'quoted';
    edit_errors: number; optimization: 'not_set' | 'optimal' | 'feasible' | 'not_solved' | 'commitment_blocked' | 'invalid_input' | 'incomplete_evidence';
    over_budget: boolean; export_ready: boolean;
  } | null
}

export interface ExactScope {
  kind: 'product' | 'store' | 'pair'
  product: string | null
  store: string | null
}

export class ReplenishmentError extends Error {
  constructor(message: string, readonly status: number, readonly code?: string,
    readonly candidates: ExactScope[] = [], readonly candidateCount = 0) { super(message) }
}

async function failure(response: Response) {
  const data = response.headers.get('content-type')?.includes('application/json') ? await response.json() : null
  const detail = data?.detail
  const message = typeof detail === 'string' ? detail : Array.isArray(detail) && typeof detail[0]?.msg === 'string'
    ? detail[0].msg : typeof detail?.message === 'string' ? detail.message
      : 'The purchase plan request failed. Check the connection and try again.'
  return new ReplenishmentError(message, response.status, detail?.code, detail?.candidates, detail?.candidate_count)
}

export async function request<T>(signal: AbortSignal, body?: object): Promise<T> {
  const response = await fetch('/api/replenishment', {
    signal, method: body ? 'POST' : 'GET', body: body ? JSON.stringify(body) : undefined,
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
  })
  if (!response.ok) throw await failure(response)
  return await response.json() as T
}

export async function verifiedCsv(signal: AbortSignal, inputs: object, evidence: EvidenceReceipt) {
  const response = await fetch('/api/replenishment/export', {
    method: 'POST', signal, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ inputs, evidence }),
  })
  if (!response.ok) throw await failure(response)
  if (!response.headers.get('content-type')?.startsWith('text/csv')) throw new Error('CSV verification response was invalid.')
  return response.text()
}

export async function compareBudget<T>(signal: AbortSignal, inputs: object, customBudget: string) {
  const response = await fetch('/api/replenishment/budget-scenarios', {
    method: 'POST', signal, headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ inputs, custom_budget: customBudget || null }),
  })
  if (!response.ok) throw await failure(response)
  return await response.json() as T
}
