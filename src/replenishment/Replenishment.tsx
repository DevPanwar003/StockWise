import BudgetScenarios from './BudgetScenarios'
import { planningLink, usePlanningContext } from '../ui/planningContext'
import { PlanningContextNote } from '../ui/PlanningContextNote'
import { summaryUnits as units } from '../ui/format'
import { formatTimestamp } from '../ui/format'
import { StatusTag, WorkflowNav } from '../ui/Workflow'
import { Fragment, useEffect, useRef, useState, type FormEvent } from 'react'
import { Database, Download, PackagePlus } from 'lucide-react'
import { Link } from 'react-router-dom'
import { InventorySourceNotice, inventorySourceLabel, stockEvidenceLabel } from '../InventorySourceNotice'
import { percent, amount } from '../demand-analytics/api'
import { saveFile } from '../forecast-studio/api'
import { ReplenishmentError, request, verifiedCsv, type Dataset, type ExactScope, type Inputs, type LeadQuote, type QuoteReference, type QuoteSources, type QuotedField, type Plan, type Row } from './api'
import '../demand-analytics/demand.css'
import './purchase.css'

import { PurchaseOrders } from './PurchaseOrders'
import { JointEvidence, JointSafetyStock, type JointOptions } from './JointSafetyStock'
import { useReadOnly } from '../capabilities'
import { MultiSupplierAdvice } from './MultiSupplierAdvice'
import { TransferAdvice } from './TransferAdvice'
import { SavedSupplierTerms } from './SavedSupplierTerms'
import { InventoryPolicy } from '../insights/InventoryPolicy'

const id = (row: Row) => JSON.stringify([row.product, row.store])
const quantity = (value: number | null) => value === null ? '—' : units(value)
const money = (cents: number | null) => cents === null ? '—' : amount(cents / 100)
const fields = [
  ['unit_cost', 'Quoted unit cost', 0, 100_000, '.01'],
  ['minimum_order', 'Minimum order', 1, 1_000_000, '1'],
  ['pack_size', 'Pack size', 1, 1_000_000, '1'],
  ['max_order', 'Maximum order', 0, 1_000_000, '1'],
  ['importance', 'Business importance', 1, 5, '1'],
  ['safety_stock', 'Manual safety stock', 0, 1_000_000, 'any'],
  ['inbound_units', 'Confirmed inbound units', 1, 1_000_000, '1'],
  ['inbound_day', 'Inbound arrival day', 1, 60, '1'],
] as const satisfies readonly [keyof Inputs, string, number, number, string][]

const fieldHelp: Partial<Record<keyof Inputs, string>> = {
  unit_cost: 'Enter the supplier quote per unit for budgeting. Confirm its currency matches the budget.',
  minimum_order: 'Enter the supplier minimum if one applies. Smaller orders may be rejected.',
  pack_size: 'Enter units per pack if required. Orders must use whole packs.',
  safety_stock: 'Use a documented buffer if automatic evidence is unavailable. Enter zero only if you choose no buffer.',
}

type ExportState = 'idle' | 'checking' | 'stale' | 'unverifiable' | 'failed' | 'exported'

function Explanation({ row, edits, change, version, leadDays, applyTerms, applyLead }: { row: Row; edits: Inputs; version: number; leadDays: number; applyTerms: (values: Inputs, source: QuoteReference) => void; applyLead: (days: number, source: LeadQuote) => void; change: (field: keyof Inputs, value: string) => void }) {
  return <div className="rp-detail">
    <div><h3>Recommendation evidence</h3><p>{row.reason}</p>
      <p>{row.stock.reason} {row.stock.source_date && `${row.stock.source_kind === 'ledger' ? 'Reconciled through' : 'Snapshot'} ${row.stock.source_date} · ${row.stock.source_age_days} days old.`}</p>
      {row.stock.source_kind && row.stock.source_kind !== 'embedded' && <p>{inventorySourceLabel(row.stock.source_kind)}</p>}
      {row.stock.ledger_receipts?.map(receipt => <p key={receipt.line_id}>Outstanding purchase order: {quantity(receipt.units)} units promised {receipt.date}</p>)}
      {!!row.stock.inbound_units && <p>Snapshot inbound · {quantity(row.stock.inbound_units)} · {row.stock.arrival_date ?? 'arrival unknown'}.
        </p>}
      {row.inbound_note && <p>{row.inbound_note}</p>}
      <p>Currently out of stock · {row.current_out_of_stock === null ? 'Unknown' : row.current_out_of_stock ? 'Yes' : 'No'}</p>
      <p>Without a new order · First depletion {row.first_depletion_day ?? (row.stock_timeline_complete ? 'none' : 'unknown')} ·
        first unmet demand {row.first_unmet_day ?? (row.stock_timeline_complete ? 'none' : 'unknown')} (days from assessment).</p>
      {row.temporary_shortage && <p>Confirmed inbound restores coverage after a temporary shortage. Earlier missed demand remains lost.</p>}
      <p>{row.forecast_model?.name ?? 'Saved model unavailable'} · {row.forecast_note}</p>
      {row.forecast_model && <p>Origin {row.forecast_model.origin} · Version {row.forecast_model.version.slice(0, 12)}</p>}
      {(!row.forecast_model || row.forecast_model.status === 'stale') && <Link className="da-text-button" to="/forecast-studio">Open Forecast Studio</Link>}
      {([['Lead time', row.lead_calibration], ['Protection period', row.protection_calibration]] as const).map(([label, calibration]) => calibration && (
        <div key={label}><p><strong>{label} · {calibration.horizon} days · {calibration.method === 'empirical'
          ? 'Empirical safety stock' : calibration.method === 'joint_empirical' ? 'Joint safety stock' : calibration.method === 'manual' ? 'Manual safety stock' : 'Automatic safety stock unavailable'}</strong>
          {calibration.source === 'fixed_origin_model_holdout' && ` · ${calibration.usable_blocks} non-overlapping holdout windows of ${calibration.candidate_windows} candidate windows`}.
          {' '}{calibration.reason}</p><JointEvidence calibration={calibration} /></div>
      ))}
      {!row.protection_calibration && <p>{row.buffer_note}</p>}
      <p>Cost · {row.cost.source === 'configured' ? 'Planner-entered quote' : row.cost.source === 'selling_price_proxy'
        ? `Selling-price proxy from ${row.cost.date}; confirm the supplier quote` : 'No supplier quote or enabled price proxy'}</p>
    </div>
    <dl>{([
      ['Expected lead-time demand', row.lead_time_demand], ['Review demand', row.review_demand],
      ['Lead-time safety stock', row.lead_safety_stock], ['Protection safety stock', row.safety_stock],
      ['Reorder point', row.reorder_point], ['Target inventory position', row.target_inventory],
      ['Review demand plus safety stock', row.target_at_receipt], ['Projected stock at receipt before ordering', row.projected_before_receipt],
      ['Starting stock', row.stock.units], ['Confirmed inbound by receipt', row.eligible_inbound],
      ['Confirmed inbound during review', row.review_inbound], ['Net requirement before pack rounding', row.needed_units],
      ['Suggested units after constraints', row.suggested_units],
      ['Review unmet demand with suggested order', row.suggested_projection?.review_unmet_units ?? null],
      ['Ending stock with suggested order', row.suggested_projection?.ending_stock ?? null],
      ['Ending safety-stock deficit with suggested order', row.suggested_projection?.safety_stock_deficit ?? null],
      ['Review unmet demand with planned order', row.planned_projection?.review_unmet_units ?? null],
      ['Ending stock with planned order', row.planned_projection?.ending_stock ?? null],
      ['Ending safety-stock deficit with planned order', row.planned_projection?.safety_stock_deficit ?? null],
      ['Projected missed units before receipt', row.prearrival_shortfall],
      ['Projected stock after the planned order arrives', row.projected_after_order],
    ] as const).map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{quantity(value)}</dd></div>)}</dl>
    <div className="rp-detail-full"><h3>Priority score</h3>
      <p>{row.priority === null ? 'More stock or forecast evidence is needed to calculate priority.' :
        `${units(row.priority_parts.lead_shortage)} lead-time shortage + ${units(row.priority_parts.time_to_depletion)} depletion timing + ${row.priority_parts.importance} business importance points.`}
        {edits.importance === undefined || edits.importance === '' ? ' Business importance uses the neutral planning value of 3 out of 5.' : ''}
      </p>
      <h3>Supplier terms and safety stock</h3>
      <p>Apply saved terms for this product and store, or enter confirmed values below. Recalculate after making changes.</p>
      <div className="rp-item-fields">{fields.map(([field, label, min, max, step]) => <label key={field}>
        <span>{label}</span><input type="number" min={min} max={max} step={step} value={edits[field] ?? ''}
          placeholder="Not configured" aria-label={label} aria-describedby={fieldHelp[field] ? `purchase-help-${field}` : undefined}
          onChange={event => change(field, event.target.value)} />
        {fieldHelp[field] && <small id={`purchase-help-${field}`}>{fieldHelp[field]}</small>}
      </label>)}</div>
      <SavedSupplierTerms version={version} product={row.product} store={row.store} values={edits} leadDays={leadDays}
        apply={applyTerms} applyLead={applyLead} />
      <InventoryPolicy leadDays={leadDays} scope={{ version, target_product: row.product, target_store: row.store,
        supplier: { product: row.product, store: row.store, unit_cost: edits.unit_cost || undefined,
          pack_size: edits.pack_size || undefined, minimum_order: edits.minimum_order || undefined, max_order: edits.max_order || undefined } }} />
    </div>
  </div>
}

function Results({ plan, inputs, dirty, loading, exportState, onExport, change, previousAuto, applyTerms, applyLead }: {
  plan: Plan; inputs: Record<string, Inputs>; dirty: boolean; loading: boolean
  exportState: ExportState; onExport: () => void; previousAuto: Record<string, number>
  applyTerms: (row: Row, values: Inputs, source: QuoteReference) => void; applyLead: (days: number, source: LeadQuote) => void
  change: (row: Row, field: keyof Inputs, value: string) => void
}) {
  const [opened, setOpened] = useState<string | null>(null)
  const [page, setPage] = useState(0)
  const pageSize = 20
  const pageIndex = Math.min(page, Math.max(0, Math.ceil(plan.rows.length / pageSize) - 1))
  const firstRow = pageIndex * pageSize
  const visibleRows = plan.rows.slice(firstRow, firstRow + pageSize)
  const summary = plan.summary
  if (plan.limited) return <section className="panel empty"><h2>Narrow the purchase plan</h2>
    <p>{plan.matching_series} series match. Use the series scope to plan up to {plan.max_series} at once.</p></section>
  if (!plan.matching_series) return <section className="panel empty"><h2>No series match the current scope.</h2>
    <p>Check the exact IDs or try a broader search. A blank search includes all series.</p></section>
  if (!summary) return null
  const anyOrders = plan.rows.some(row => row.planned_units > 0)
  const total = (values: (number | null | undefined)[]) =>
    values.every((item): item is number => item != null) ? values.reduce((sum, item) => sum + item, 0) : null
  const missedBefore = total(plan.rows.map(row => row.prearrival_shortfall))
  const missedAfter = total(plan.rows.map(row => row.planned_projection?.review_unmet_units))
  const bufferDeficit = total(plan.rows.map(row => row.planned_projection?.safety_stock_deficit))
  const budgetLimit = plan.rows.some(row => (row.budget_shortfall_units ?? 0) > 0)
  const firstMissedDay = plan.rows.reduce<number | null>((first, row) => row.first_unmet_day == null
    ? first : first == null ? row.first_unmet_day : Math.min(first, row.first_unmet_day), null)
  const simulated = plan.rows.some(row => row.stock.source_kind === 'simulated')
  return <div className="rp-results workflow-target" id="rp-results">
    <section className="panel rp-plan-summary" aria-label="Purchase plan summary">
      <strong>{plan.rows.filter(row => row.planned_units > 0).length} order lines in this plan</strong>
      <StatusTag value={dirty ? 'Changes pending' : summary.export_ready ? 'Export evidence available' : 'Export evidence unavailable'}
        tone={dirty || !summary.export_ready ? 'warning' : 'neutral'} />
    </section>
    <div className="kpi-grid rp-kpis">
      <article className="panel kpi"><h2>Priced order cost</h2><strong className="kpi-value">{money(summary.known_cost_cents)}</strong>
        <p className="kpi-note">Supplier quotes {money(summary.quoted_cost_cents)} · Selling-price estimates {money(summary.proxy_cost_cents)} · {summary.unpriced_orders} unpriced order lines</p></article>
      <article className="panel kpi"><h2>Planning budget</h2><strong className="kpi-value">{money(summary.budget_cents)}</strong>
        <p className="kpi-note">{summary.budget_cents === null ? 'No budget applied' : summary.over_budget ? 'Edits exceed budget' : summary.budget_basis === 'unverified' ? 'Remaining budget unknown' : `${money(summary.budget_remaining_cents)} remaining · ${money(summary.manual_reserved_cents)} reserved for manual orders`}</p></article>
      <article className="panel kpi"><h2>Budget optimization</h2><strong className="kpi-value">{dirty ? 'Recalculate' : { invalid_input: 'Invalid input', incomplete_evidence: 'Incomplete evidence', optimal: 'Optimal', feasible: 'Feasible', not_solved: 'Unavailable', commitment_blocked: 'Commitments blocked', not_set: 'Not run' }[summary.optimization]}</strong>
        <p className="kpi-note">Automatic allocation after manual commitments</p></article>
    </div>
    <section className="panel cc-card" aria-label="Estimated buying outcomes">
      <h2>What this plan covers</h2>
      {dirty ? <p>Recalculate to see the effect of your changes.</p> : <>
        <p>Projected missed units before delivery: <strong>{quantity(missedBefore)}</strong> ·
          {' '}Unmet units during review: <strong>{quantity(missedAfter)}</strong> ·
          {' '}Units below the ending safety buffer: <strong>{quantity(bufferDeficit)}</strong></p>
        {firstMissedDay != null && <p>Without a new order, the earliest projected shortage starts on day {firstMissedDay} after assessment.</p>}
        {summary.optimization === 'optimal' && ((missedBefore ?? 0) > 0 || (missedAfter ?? 0) > 0 || (bufferDeficit ?? 0) > 0) &&
          <p>Optimal means the allocation is best under the entered constraints. This plan still leaves demand or stock buffer uncovered.</p>}
        {(missedBefore ?? 0) > 0 && <p>Check receipts and ask whether the supplier can deliver sooner. This order cannot cover demand before it arrives.</p>}
        {budgetLimit && <p>The budget limited quantities. Compare projected missed units and purchase cost before changing the budget. Increasing the service target cannot release funds reserved for other orders.</p>}
        {missedAfter === null && <p>Some items lack a usable plan. Check forecast coverage, stock and the approved safety buffer.</p>}
        {(missedAfter ?? 0) > 0 && !simulated && <p>Consider a transfer if the donor has verified spare stock and can deliver in time.</p>}
        {simulated && <p>Illustrative outcomes from DEMO/SIMULATED stock. Verify actual stock before buying.</p>}
      </>}
    </section>
    <section className="panel" aria-labelledby="rp-table">
      <header className="panel-head"><div><h2 id="rp-table">Prioritized purchase plan</h2>
        <p>{plan.assumptions.lead_days}-day lead · {plan.assumptions.review_days}-day review · {percent(plan.assumptions.service_level)} nominal service target</p></div>
        <button className="button rp-export" type="button"
          disabled={dirty || loading || exportState === 'checking' || (exportState === 'stale' || exportState === 'unverifiable') || !plan.evidence || !summary.export_ready || !anyOrders}
          onClick={onExport}><Download size={15} aria-hidden /> {exportState === 'checking' ? 'Checking evidence…' : 'Export purchase plan'}</button>
      </header>
      <p className="da-panel-note">Manual commitments reserve budget first. The solver allocates affordable packs to reduce projected review shortages and ending safety-stock deficits. Clear a manual quantity to return the series to automatic allocation.</p>
      {plan.evidence && <p className="da-panel-note">Calculated {formatTimestamp(plan.evidence.calculated_at)} · Dataset v{plan.dataset.version} · As of {plan.dataset.as_of}. Export verifies that evidence still matches. This does not update inventory observation dates.</p>}
      {exportState === 'checking' && <p className="rp-alert" role="status">Checking plan evidence and preparing the CSV…</p>}
      {exportState === 'exported' && <p className="rp-alert" role="status">Verified purchase plan exported.</p>}
      {dirty && <p className="rp-alert" role="status">Apply changes to recalculate the plan and export current quantities.</p>}
      {summary.budget_basis === 'estimated' && <p className="rp-alert" role="status">Budget compliance is estimated using enabled selling-price proxies. Confirm supplier quotes before purchasing.</p>}
      {summary.optimization === 'feasible' && <p className="rp-alert" role="status">The allocation passed budget and supplier checks. The solver did not prove optimality.</p>}
      {summary.over_budget && <p className="rp-alert" role="alert">Manual quantities exceed the budget. Reduce the quantities or revise the budget.</p>}
      {summary.budget_cents !== null && summary.unpriced_orders > 0 && <p className="rp-alert" role="alert">Enter quotes for unpriced orders before exporting a budgeted plan.</p>}
      {summary.edit_errors > 0 && <p className="rp-alert" role="alert">Correct invalid quantities before exporting.</p>}
      {summary.optimization === 'incomplete_evidence' && <p className="rp-alert" role="alert">Complete the missing planning evidence before exporting this plan.</p>}
      {summary.optimization === 'not_solved' && <p className="rp-alert" role="alert">The solver could not verify an automatic allocation. Narrow the scope and try again.</p>}
      {plan.rows.length ? <div className="table-scroll da-table rp-table" role="region" aria-label="Purchase plan data" tabIndex={0}>
        <table><thead><tr><th scope="col">Product / store</th><th scope="col">Stock</th><th scope="col">Inventory urgency</th><th scope="col">Priority</th>
          <th scope="col">Unrestricted suggestion</th><th scope="col">Plan quantity</th><th scope="col">Plan cost</th><th scope="col">Plan decision</th></tr></thead>
          <tbody>{visibleRows.map(row => <Fragment key={id(row)}>
            <tr><th scope="row"><button type="button" className="da-text-button" aria-expanded={id(row) === opened}
              onClick={() => setOpened(id(row) === opened ? null : id(row))}>{row.product}</button><small>{row.store ?? '—'}</small></th>
              <td>{quantity(row.stock.units)}<small>{row.stock.source_kind === 'embedded' && row.stock.provenance === 'observed' ? 'observed' : stockEvidenceLabel(row.stock.units, row.stock.source_kind, row.stock.provenance, row.stock.source_age_days)}</small></td>
              <td><span className={`rp-urgency ${row.urgency === 'Expedite review' ? 'rp-urgent' : ''}`}>{row.urgency}</span></td>
              <td>{quantity(row.priority)}</td><td>{quantity(row.suggested_units)}<small>Cost {money(row.estimated_suggested_cost_cents)}</small></td>
              <td><input type="number" min={0} max={1_000_000} step={1} disabled={row.suggested_units === null && !inputs[id(row)]?.order_units}
                aria-label={`Order quantity for ${row.product}${row.store ? ' at ' + row.store : ''}`}
                placeholder={String(row.planned_units)} value={inputs[id(row)]?.order_units ?? ''}
                onChange={event => change(row, 'order_units', event.target.value)} />
                <small>Final {quantity(row.planned_units)} · Automatic {quantity(row.automatic_units)}{row.manual_units !== null && ` · Manual ${quantity(row.manual_units)}`}</small>
                {previousAuto[id(row)] !== undefined && previousAuto[id(row)] !== row.automatic_units && <small>Automatic allocation changed from {quantity(previousAuto[id(row)])} to {quantity(row.automatic_units)}</small>}
                {row.edit_error && <small className="rp-invalid">{row.edit_error}</small>}</td>
              <td>{money(row.planned_cost_cents)}</td><td><span>{row.plan_status}</span>{(row.suggested_units === null || row.purchase_feasibility === 'supplier_limited' || row.purchase_feasibility === 'planning_limit') && <small>{row.reason}</small>}
                {!!row.budget_shortfall_units && <small>{quantity(row.budget_shortfall_units)} units below unrestricted suggestion</small>}
                {!!row.planned_projection?.review_unmet_units && <small>{quantity(row.planned_projection.review_unmet_units)} units of review demand projected unmet</small>}</td>
            </tr>
            {id(row) === opened && <tr><td colSpan={8}><Explanation row={row} version={plan.dataset.version} leadDays={plan.assumptions.lead_days} edits={inputs[id(row)] ?? {}}
              applyTerms={(values, source) => applyTerms(row, values, source)} applyLead={applyLead}
              change={(field, value) => change(row, field, value)} /></td></tr>}
          </Fragment>)}</tbody>
        </table>
      </div> : <p className="da-panel-note">No series match the current scope.</p>}
      {plan.rows.length > pageSize && <nav className="rp-apply" aria-label="Purchase plan pages">
        <button className="button" type="button" disabled={pageIndex === 0} onClick={() => setPage(pageIndex - 1)}>Previous rows</button>
        <span role="status">Rows {firstRow + 1}–{firstRow + visibleRows.length} of {plan.rows.length} · One shared budget across all rows</span>
        <button className="button" type="button" disabled={firstRow + pageSize >= plan.rows.length} onClick={() => setPage(pageIndex + 1)}>Next rows</button>
      </nav>}
      <div className="rp-apply"><button className="button rp-submit" type="submit" disabled={!dirty || loading}>Apply plan changes</button></div>
    </section>
  </div>
}

export default function Replenishment() {
  const linked = usePlanningContext()
  const readOnly = useReadOnly()
  const [dataset, setDataset] = useState<Dataset | null>(null)
  const [catalogReady, setCatalogReady] = useState(false)
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)
  const [scope, setScope] = useState('')
  const [selection, setSelection] = useState<ExactScope | null>(null)
  const [ambiguity, setAmbiguity] = useState<ReplenishmentError | null>(null)
  const [joint, setJoint] = useState<JointOptions | null>(null)
  const [lead, setLead] = useState('')
  const [review, setReview] = useState('')
  const [service, setService] = useState('95')
  const [budget, setBudget] = useState('')
  const [estimate, setEstimate] = useState(false)
  const [proxy, setProxy] = useState(false)
  const [inputs, setInputs] = useState<Record<string, Inputs>>({})
  const quoteReferences = useRef<Record<string, QuoteSources>>({})
  const leadQuote = useRef<LeadQuote | null>(null)

  function clearInputs() {
    setInputs({})
    quoteReferences.current = {}
    leadQuote.current = null
  }
  const [loading, setLoading] = useState(false)
  const [plan, setPlan] = useState<Plan | null>(null)
  const [dirty, setDirty] = useState(false)
  const [previousAuto, setPreviousAuto] = useState<Record<string, number>>({})
  const running = useRef<AbortController | null>(null)
  const calculatedInputs = useRef<object | null>(null)
  const [exportState, setExportState] = useState<ExportState>('idle')

  useEffect(() => {
    const controller = new AbortController()
    void request<{ dataset: Dataset | null }>(controller.signal).then(data => {
      if (!controller.signal.aborted) setDataset(data.dataset)
    }).catch((failure: Error) => { if (!controller.signal.aborted) setError(failure.message) })
      .finally(() => { if (!controller.signal.aborted) setCatalogReady(true) })
    return () => controller.abort()
  }, [revision])
  useEffect(() => () => running.current?.abort(), [])

  function changeScope(query: string, exact: ExactScope | null) {
    running.current?.abort()
    running.current = null
    setLoading(false)
    setScope(query)
    setSelection(exact)
    setAmbiguity(null)
    clearInputs()
    setPlan(null)
    setPreviousAuto({})
    calculatedInputs.current = null
    setExportState('idle')
    setError('')
    setDirty(true)
  }

  useEffect(() => {
    if (linked.scope && dataset?.version === linked.scope.version) {
      setSelection({ kind: 'pair', product: linked.scope.product, store: linked.scope.store })
    }
  }, [linked.scope, dataset?.version])

  async function calculate(event: FormEvent) {
    event.preventDefault()
    if (!dataset || !catalogReady || running.current) return
    const controller = new AbortController()
    running.current = controller
    setLoading(true)
    setAmbiguity(null)
    setError('')
    try {
      const items = Object.entries(inputs).flatMap(([key, values]) => {
        const [product, store] = JSON.parse(key)
        if (Boolean(values.inbound_units) !== Boolean(values.inbound_day)) {
          throw new Error(`Enter both confirmed inbound units and the arrival day for ${product}${store ? ' at ' + store : ''}.`)
        }
        const entries = Object.entries(values).filter(([, value]) => value !== '')
          .map(([field, value]) => [field, field === 'unit_cost' ? value : Number(value)])
        const quote_sources = quoteReferences.current[key]
        return entries.length ? [{ product, store, ...Object.fromEntries(entries),
          ...(quote_sources && Object.keys(quote_sources).length ? { quote_sources } : {}) }] : []
      })
      const submitted = {
        version: dataset.version, scope: selection ? '' : scope, selection, lead_days: Number(lead), review_days: Number(review),
        service_level: Number((Number(service) / 100).toFixed(5)), budget: budget || null, estimate_stock: estimate,
        use_price_proxy: proxy, items, ...(joint ? { joint } : {}),
        ...(leadQuote.current ? { lead_quote: leadQuote.current } : {}),
      }
      const result = await request<Plan>(controller.signal, submitted)
      if (running.current === controller && !controller.signal.aborted) {
        calculatedInputs.current = submitted
        setDataset(result.dataset)
        setPreviousAuto(Object.fromEntries((plan?.rows ?? []).map(row => [id(row), row.automatic_units])))
        setPlan(result)
        setDirty(false)
        setExportState('idle')
      }
    } catch (failure) {
      if (running.current === controller && !controller.signal.aborted) {
        if (failure instanceof ReplenishmentError && failure.code === 'scope_ambiguous') setAmbiguity(failure)
        setError(failure instanceof Error ? failure.message : 'Could not calculate the plan.')
        if (failure instanceof ReplenishmentError && failure.code === 'dataset_changed') {
          setPlan(null)
          calculatedInputs.current = null
          clearInputs()
          setSelection(null)
          setScope('')
          setDirty(true)
          setCatalogReady(false)
          setRevision(value => value + 1)
        }
      }
    } finally {
      if (running.current === controller) running.current = null
      if (!controller.signal.aborted) setLoading(false)
    }
  }

  async function exportCurrent() {
    if (!plan?.evidence || !calculatedInputs.current || dirty || exportState === 'stale' || exportState === 'unverifiable' || running.current) return
    const controller = new AbortController()
    running.current = controller
    setError('')
    setExportState('checking')
    try {
      const file = await verifiedCsv(controller.signal, calculatedInputs.current, plan.evidence)
      if (controller.signal.aborted || running.current !== controller) return
      saveFile(file, 'text/csv;charset=utf-8', 'stockwise-purchase-plan-' + plan.dataset.as_of + '.csv')
      setExportState('exported')
    } catch (failure) {
      if (controller.signal.aborted) return
      if (failure instanceof ReplenishmentError && failure.status === 409) {
        const unverifiable = failure.code === 'unverifiable'
        setExportState(unverifiable ? 'unverifiable' : 'stale')
        setError(unverifiable ? failure.message : 'Stale plan. ' + failure.message)
        if (failure.code === 'dataset_changed') {
          clearInputs()
          setCatalogReady(false)
          setRevision(value => value + 1)
        }
      } else {
        setExportState('failed')
        setError(failure instanceof ReplenishmentError && failure.status < 500
          ? 'Export failed. ' + failure.message
          : 'Plan verification is unavailable. Check the connection and retry export.')
      }
    } finally {
      if (running.current === controller) running.current = null
    }
  }

  return <div className="demand-analytics replenishment">
    <div className="overview-head da-heading"><div><h1>Replenishment</h1><p>Build a purchase plan from dated stock, saved forecasts, and supplier constraints.</p></div>
      {dataset && <div className="da-version"><Database size={17} aria-hidden /><div>
        <strong>Dataset v{dataset.version} · {dataset.as_of}</strong><span title={dataset.filename}>{dataset.filename}</span></div></div>}
    </div>
    {!catalogReady && <p className="da-status" role="status">Loading purchase planning data…</p>}
    {error && <p className="rp-alert" role="alert">{error}
      {!dataset && <button type="button" className="da-text-button" onClick={() => { setError(''); setCatalogReady(false); setRevision(value => value + 1) }}> Retry</button>}</p>}
    {catalogReady && !dataset && !error && <section className="panel empty"><span className="empty-icon"><PackagePlus size={24} aria-hidden /></span>
      <h2>No active dataset</h2><p>Activate a CSV with stock observations and train forecasts before planning orders.</p><Link className="button" to="/data-center">Open Data Center</Link>
    </section>}
    {dataset && <WorkflowNav sections={[
      ['rp-scope', 'Purchase scope'], ['rp-settings', 'Planning assumptions'],
      ...(plan && plan.summary ? [['rp-results', 'Plan and supplier terms']] as const : []),
      ...(!readOnly ? [['rp-orders', 'Purchase orders and receipts']] as const : []),
    ]} />}
    <PlanningContextNote scope={selection?.product === linked.scope?.product && selection?.store === linked.scope?.store ? linked.scope : undefined} warning={linked.warning} />
    {plan?.rows.length === 1 && <p><Link to={planningLink('/decisions', linked.workspace, {
      version: plan.dataset.version, product: plan.rows[0].product, store: plan.rows[0].store, origin: plan.rows[0].forecast_model?.origin,
    }, 'purchase')}>Review a purchase decision for this series</Link></p>}
    {dataset && <form className="rp-form" onSubmit={calculate}>
      <fieldset disabled={linked.checking || !catalogReady || exportState === 'checking'}>
        <section className="panel da-filters" aria-labelledby="rp-scope">
          <div className="da-filter-heading"><h2 className="workflow-target" id="rp-scope">Purchase scope</h2></div>
          <div className="rp-fields">
            <label><span>Scope mode</span><select value={selection?.kind ?? 'search'}
              onChange={event => {
                const kind = event.target.value as ExactScope['kind'] | 'search'
                changeScope('', kind === 'search' ? null : { kind, product: null, store: null })
              }}>
              <option value="search">Search</option><option value="product">Exact product</option>
              <option value="store">Exact store</option><option value="pair">Exact product and store</option>
            </select></label>
            {!selection && <label><span>Series scope</span><input value={scope} maxLength={4096}
              placeholder="e.g. SKU-1001 | STORE-01" aria-describedby="rp-scope-help"
              onChange={event => changeScope(event.target.value, null)} /></label>}
            {selection && selection.kind !== 'store' && <label><span>Exact product ID</span>
              <input required value={selection.product ?? ''} maxLength={4096}
                onChange={event => changeScope('', { ...selection, product: event.target.value })} /></label>}
            {selection && selection.kind !== 'product' && <label><span>Exact store ID</span>
              <input required={selection.kind === 'store'} value={selection.store ?? ''} maxLength={4096}
                placeholder={selection.kind === 'pair' ? 'Blank for a series without a store' : undefined}
                onChange={event => changeScope('', { ...selection, store: event.target.value || null })} /></label>}
          </div>
          <p className="rp-note" id="rp-scope-help">Search by product, store, or both. Blank search includes all series. Exact modes preserve case, punctuation, and leading zeros. Changing scope clears item edits.</p>
          {ambiguity && <ul className="rp-scope-choices" aria-label="Exact scope choices">
            {ambiguity.candidates.map(candidate => <li key={JSON.stringify(candidate)}>
              <button type="button" className="da-text-button" onClick={() => changeScope('', candidate)}>
                {candidate.kind === 'product' ? `Product “${candidate.product}”` : candidate.kind === 'store'
                  ? `Store “${candidate.store}”` : `Product “${candidate.product}” · Store “${candidate.store}”`}
              </button>
            </li>)}
            {ambiguity.candidateCount > ambiguity.candidates.length && <li>Showing {ambiguity.candidates.length} of {ambiguity.candidateCount} choices. Enter an exact ID to select another.</li>}
          </ul>}
        </section>
      </fieldset>
      <fieldset disabled={!catalogReady || loading || exportState === 'checking'}>
        <section className="panel da-filters" aria-labelledby="rp-settings">
          <div className="da-filter-heading"><h2 className="workflow-target" id="rp-settings">Planning assumptions</h2></div>
          <h3>Purchasing setup</h3>
          <p className="rp-note">Start with delivery time and how often you review stock. Calculate a draft, then open a product row to apply saved supplier terms or enter confirmed costs, order limits and safety stock.</p>
          <div className="rp-fields">
            <label><span>Supplier lead days</span><input required type="number" min={1} max={30} value={lead}
              aria-label="Supplier lead days" aria-describedby="supplier-lead-help"
              onChange={event => { setLead(event.target.value); leadQuote.current = null; setDirty(true) }} />
              <small id="supplier-lead-help">Delivery time determines how much demand could go unmet before the order arrives.</small></label>
            <label><span>Review period (days)</span><input required type="number" min={1} max={30} value={review}
              onChange={event => { setReview(event.target.value); setDirty(true) }} /></label>
            <label><span>Service target (%)</span><input type="number" required min={50} max={99.9} step=".1" value={service}
              onChange={event => { setService(event.target.value); setDirty(true) }} /></label>
            <JointSafetyStock value={joint} onChange={value => { setJoint(value); setDirty(true) }} />
            <label><span>Budget (optional)</span><input type="number" min={0} max={1_000_000_000} step=".01" value={budget}
              placeholder="No budget" onChange={event => { setBudget(event.target.value); setDirty(true) }} /></label>
          </div>
          <div className="rp-options">
            <label><input type="checkbox" checked={estimate} disabled={!dataset.inventory_mapped}
              onChange={event => { setEstimate(event.target.checked); setDirty(true) }} /> Use eligible stock estimates</label>
            <label><input type="checkbox" checked={proxy} onChange={event => { setProxy(event.target.checked); setDirty(true) }} /> Use observed selling price as a cost proxy</label>
            <button type="submit" className="button rp-submit">{(exportState === 'stale' || exportState === 'unverifiable') ? 'Recalculate plan' : 'Calculate purchase plan'}</button>
          </div>
          <p className="rp-note">Orders use whole units and respect configured pack sizes. Leave missing supplier constraints blank. Enter manual costs and budget in the same currency. Saved supplier terms retain the recorded quote currency. The selling-price proxy is an estimate.</p>
          <InventorySourceNotice dataset={dataset} className="rp-note" />
        </section>
        {loading && <p className="da-status" role="status">Calculating order quantities and checking constraints…</p>}
        {plan && <Results plan={plan} inputs={inputs} dirty={dirty} loading={loading} exportState={exportState} previousAuto={previousAuto} onExport={() => void exportCurrent()}
          applyTerms={(row, values, source) => {
            const key = id(row)
            quoteReferences.current[key] = { ...quoteReferences.current[key], ...Object.fromEntries(Object.keys(values).map(field => [field, source])) }
            setInputs(previous => ({ ...previous, [key]: { ...previous[key], ...values } })); setDirty(true)
          }}
          applyLead={(days, source) => { leadQuote.current = source; setLead(String(days)); setDirty(true) }}
          change={(row, field, value) => {
            const key = id(row)
            if (quoteReferences.current[key]) delete quoteReferences.current[key][field as QuotedField]
            setInputs({ ...inputs, [key]: { ...inputs[key], [field]: value } }); setDirty(true)
          }} />}
        {plan?.summary && plan.summary.budget_cents !== null && plan.rows.length > 0 && !dirty && !loading && calculatedInputs.current &&
          <BudgetScenarios key={plan.evidence?.id} inputs={calculatedInputs.current}
            target={plan.assumptions.service_level} />}
      </fieldset>
      <details className="panel rp-rules"><summary>How the planner calculates recommendations</summary>
        <ul>
          <li>Confirmed inbound arrives before demand on its scheduled day. A new order arrives after the last lead-time day and before review demand begins. The net requirement covers each review day in sequence and meets ending safety stock. Earlier missed sales stay lost.</li>
          <li>Reorder point is lead-demand plus lead-time safety stock. Target inventory position covers lead plus review demand and the protection buffer. Automatic buffers use signed cumulative forecast errors from separate, non-overlapping holdout windows of the same length. The nominal target applies to demand over that window. Earlier stockouts and fill rate can differ. A manual buffer can be entered when automatic evidence is unavailable.</li>
          <li>Priority is a planning heuristic. It awards up to 50 points for relative lead-time shortage, up to 30 for depletion timing, and up to 20 for planner-entered importance.</li>
          <li>Lead time is fixed. Confirmed inbound requires both a quantity and an arrival day, counted from the day after assessment. Undated, due or overdue, and out-of-window inbound is excluded unless the planner provides an eligible override. Selling-price proxies are opt-in estimates. Budget feasibility is conditional on supplied costs.</li>
        </ul>
      </details>
    </form>}
    {!readOnly && dataset && <MultiSupplierAdvice key={'multi-' + dataset.version} version={dataset.version} />}
    {!readOnly && dataset && <TransferAdvice key={'transfer-' + dataset.version} version={dataset.version} plannerInputs={inputs} />}
    <div className="workflow-target" id="rp-orders"><PurchaseOrders version={dataset?.version}
      verified={plan?.evidence && plan.summary?.export_ready && calculatedInputs.current && !dirty && !loading &&
        (exportState === 'idle' || exportState === 'exported') && plan.rows.some(row => row.planned_units > 0)
        ? { inputs: calculatedInputs.current, evidence: plan.evidence,
          lines: plan.rows.filter(row => row.planned_units > 0).map(row => ({
            product: row.product, store: row.store, quantity: row.planned_units,
          })) } : undefined} /></div>
  </div>
}
