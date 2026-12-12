import { CurrencySelect } from '../ui/CurrencySelect'
import { useEffect, useState } from 'react'
import { supplierRequest, type Page, type Supplier } from '../insights/supplierApi'
import { useReadOnly } from '../capabilities'
import { percent, units } from '../demand-analytics/api'
import type { SafetyCalibration } from './api'

export type JointOptions = { supplier_id: string; currency: string; max_lead_days: number; min_samples: number }

export function JointSafetyStock({ value, onChange }: { value: JointOptions | null; onChange: (value: JointOptions | null) => void }) {
  const [suppliers, setSuppliers] = useState<Supplier[]>([])
  const [status, setStatus] = useState('')
  const readOnly = useReadOnly()
  const enabled = value !== null && !readOnly
  useEffect(() => {
    if (!enabled) return
    const controller = new AbortController()
    setStatus('Loading suppliers…')
    async function load() {
      const rows: Supplier[] = []
      let offset: number | null = 0
      while (offset !== null && !controller.signal.aborted) {
        const page: Page<Supplier> = await supplierRequest('?offset=' + offset, { signal: controller.signal })
        rows.push(...page.rows)
        offset = page.next_offset
      }
      if (controller.signal.aborted) return
      const active = rows.filter(row => !row.archived)
      setSuppliers(active)
      setStatus(active.length ? '' : 'Add a supplier in Supplier Management to use joint safety stock.')
    }
    void load().catch(() => { if (!controller.signal.aborted) setStatus('Could not load saved suppliers.') })
    return () => controller.abort()
  }, [enabled])

  if (readOnly) return null
  return <>
    <label><span>Safety stock method</span><select value={value ? 'joint' : 'fixed'} onChange={event => onChange(
      event.target.value === 'fixed' ? null : { supplier_id: '', currency: '', max_lead_days: 14, min_samples: 20 })}>
      <option value="fixed">Fixed lead-time calibration</option><option value="joint">Joint demand and supplier lead time</option>
    </select></label>
    {value && <>
      <label><span>Historical supplier</span><select required value={value.supplier_id}
        onChange={event => onChange({ ...value, supplier_id: event.target.value })}>
        <option value="">Select supplier</option>
        {suppliers.map(row => <option key={row.id} value={row.id}>{row.code} · {row.name}</option>)}
      </select></label>
      <label><span>Supplier history currency</span><CurrencySelect required value={value.currency}
        onChange={event => onChange({ ...value, currency: event.target.value.toUpperCase() })} /></label>
      <label><span>Maximum modeled lead days</span><input required type="number" min={1} max={30}
        value={Number.isNaN(value.max_lead_days) ? '' : value.max_lead_days}
        onChange={event => onChange({ ...value, max_lead_days: event.target.valueAsNumber })} /></label>
      <label><span>Minimum joint evidence samples</span><input required type="number" min={5} max={100}
        value={Number.isNaN(value.min_samples) ? '' : value.min_samples}
        onChange={event => onChange({ ...value, min_samples: event.target.valueAsNumber })} /></label>
      {status && <p role="status">{status}</p>}
    </>}
  </>
}

export function JointEvidence({ calibration }: { calibration: SafetyCalibration | null }) {
  const evidence = calibration?.joint_evidence
  if (!evidence) return null
  const training = evidence.calibration_suppliers
  const testing = evidence.holdout_suppliers
  return <p>Calibration: {evidence.calibration_paths} demand paths and {training.completed ?? 0} supplier leads.
    {' '}Holdout: {evidence.holdout_paths} paths and {testing.completed ?? 0} supplier leads.
    {' '}{(training.censored ?? 0) + (testing.censored ?? 0)} open beyond modeled window.
    {evidence.holdout && <> Buffer {calibration?.units === null ? 'Unavailable' : units(calibration?.units ?? 0)} units.
      {' '}Simulated holdout coverage {percent(evidence.holdout.coverage)} and unit fill {evidence.holdout.fill_rate === null ? 'unavailable' : percent(evidence.holdout.fill_rate)}
      {' '}across {evidence.holdout.pairs} paired scenarios.</>}</p>
}
