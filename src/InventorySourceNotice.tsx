import { Link } from 'react-router-dom'

export interface InventorySource {
  inventory_mapped: boolean
  inventory_ledger_series?: number
  inventory_column?: string | null
  inventory_candidates?: { column: string; confidence: number }[]
  inventory_series_with_snapshots?: number
  inventory_snapshot?: { source: string; snapshot_date: string; matched: number } | null
}

export function inventorySourceLabel(source: string) {
  switch (source) {
    case 'ledger': return 'Reconciled inventory ledger'
    case 'uploaded': return 'Uploaded inventory'
    case 'manual': return 'Manually entered inventory'
    case 'simulated': return 'DEMO/SIMULATED inventory'
    default: return 'Sales CSV inventory'
  }
}

export function stockEvidenceLabel(units: number | null, source?: string, provenance?: string, age?: number | null) {
  if (source === 'simulated') return units === null ? 'Simulated stock unavailable' : 'DEMO/SIMULATED'
  if (units === null) return age != null && age > 0 ? 'Unavailable · older count on file' : 'Stock unavailable'
  if (provenance === 'estimated') return 'Estimated stock'
  if (age != null && age > 0) return 'Older observation'
  return source && source !== 'embedded' ? inventorySourceLabel(source) : 'Observed'
}

export function InventorySourceNotice({ dataset, className }: { dataset: InventorySource; className: string }) {
  const snapshot = dataset.inventory_snapshot
  if (dataset.inventory_ledger_series) return <p className={className}>
    <strong>Reconciled ledger</strong> governs {dataset.inventory_ledger_series} series. Other series retain snapshot inventory.
    {snapshot?.source === 'simulated' && ' Remaining snapshot stock is DEMO/SIMULATED.'}
  </p>
  if (snapshot) {
    return <p className={className}><strong>{inventorySourceLabel(snapshot.source)}</strong> · {snapshot.snapshot_date}
      {' · '}{snapshot.matched} matched series. {snapshot.source === 'simulated' && 'Synthetic stock for demonstration only. Do not use these figures to place orders. '}
      <Link to="/data-center#inventory-snapshots">Manage inventory snapshots</Link></p>
  }
  if (dataset.inventory_mapped) {
    if (dataset.inventory_series_with_snapshots !== 0) return null
    return <p className={className}>The mapped column {dataset.inventory_column} produced no valid stock snapshots.
      Open the active version’s quality report in <Link to="/data-center">Data Center</Link> to review the counts, dates, and identifiers.</p>
  }
  return <p className={className}>
    {dataset.inventory_candidates?.length ? 'The active CSV has potential stock columns, but none is mapped. ' :
      'The active CSV has no mapped or recognized on-hand stock column. '}
    In <Link to="/data-center">Data Center</Link>, open the active version and choose <strong>Remap as new version</strong> if an
    existing column holds on-hand counts. Otherwise, <Link to="/data-center#inventory-snapshots">add a separate inventory snapshot</Link>.
  </p>
}
