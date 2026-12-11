import { useEffect, useState, type ChangeEvent } from 'react'
import { useReadOnly } from '../capabilities'
import { inventorySourceLabel } from '../InventorySourceNotice'
import './inventory-workspace.css'

const roles = [
  ['product', 'Product ID'], ['store', 'Store ID'], ['units', 'On-hand stock'],
  ['date', 'Snapshot date'], ['inbound', 'Inbound quantity'], ['arrival', 'Inbound arrival date'],
] as const
type Source = 'uploaded' | 'manual' | 'simulated'
type Pair = { product: string; store: string | null }
type Manual = Pair & { units: string; inbound: string; arrival: string }
interface Snapshot {
  id: string; source: Source; snapshot_date: string; created_at: string; matched: number; errors: number; warnings: number
}
interface Detail extends Snapshot {
  name?: string
  rows: (Pair & { units: number; inbound: number | null; arrival: string | null })[]
  report: { total: number; unmatched_pairs: number; unmatched_products: string[]; unmatched_stores: string[]
    issues: { record: number | null; code: string; message: string; severity: string }[] }
}
interface Catalog {
  dataset: { version: number; as_of: string; store_required: boolean } | null
  active: Snapshot | null; history: Snapshot[]; series: Pair[]; next_offset: number | null
}
interface Preview { columns: string[]; rows: string[][]; mapping: Record<string, string>; candidates: Record<string, string[]> }
const pairKey = (pair: Pair) => JSON.stringify([pair.product, pair.store])

async function request<T>(path = '', body?: object, signal?: AbortSignal): Promise<T> {
  const result = await fetch('/api/inventory-snapshots' + path, {
    signal, method: body ? 'POST' : 'GET', body: body && JSON.stringify(body),
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
  })
  const data = result.headers.get('content-type')?.includes('application/json') ? await result.json() : null
  if (!result.ok || !data) throw new Error(typeof data?.detail === 'string' ? data.detail
    : data?.detail?.[0]?.msg ?? 'Inventory request failed. Refresh and try again.')
  return data as T
}

export function InventoryWorkspace({ version }: { version: number }) {
  const readOnly = useReadOnly()
  const [catalog, setCatalog] = useState<Catalog | null>(null)
  const [mode, setMode] = useState<Source>('uploaded')
  const [day, setDay] = useState('')
  const [incremental, setIncremental] = useState(false)
  const [file, setFile] = useState<{ name: string; csv: string } | null>(null)
  const [preview, setPreview] = useState<Preview | null>(null)
  const [mapping, setMapping] = useState<Record<string, string>>({})
  const [manual, setManual] = useState<Manual[]>([])
  const [pair, setPair] = useState('')
  const [detail, setDetail] = useState<Detail | null>(null)
  const [selection, setSelection] = useState<{ target: string | null; expected: string | null } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [visibleRows, setVisibleRows] = useState(20)
  const [revision, setRevision] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    void request<Catalog>('', undefined, controller.signal).then(result => {
      if (!controller.signal.aborted) {
        setCatalog(result)
        setDay(previous => previous || result.dataset?.as_of || '')
      }
    }).catch(error => { if (!controller.signal.aborted) setError(error.message) })
    return () => controller.abort()
  }, [version, revision])

  async function run(action: () => Promise<void>) {
    setBusy(true)
    setError('')
    setMessage('')
    try { await action() } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Inventory request failed.')
    } finally { setBusy(false) }
  }

  function loadCsv(event: ChangeEvent<HTMLInputElement>) {
    const selected = event.target.files?.[0]
    event.target.value = ''
    if (!selected) return
    setPreview(null)
    setFile(null)
    void run(async () => {
      if (!/\.csv$/i.test(selected.name) || selected.size > 400_000) throw new Error('Choose a .csv file up to 400 KB.')
      const csv = new TextDecoder('utf-8', { fatal: true }).decode(await selected.arrayBuffer())
      const result = await request<Preview>('/preview', { csv })
      setFile({ csv, name: selected.name.slice(0, 160) })
      setPreview(result)
      const detected = { ...result.mapping }
      if (!catalog?.dataset?.store_required) delete detected.store
      setMapping(detected)
      const dates = [...new Set(result.rows.map(row => row[result.columns.indexOf(detected.date)]?.trim()).filter(Boolean))]
      if (dates.length === 1 && /^\d{4}-\d{2}-\d{2}$/.test(dates[0])) setDay(dates[0])
    })
  }

  function show(next: Detail) {
    setDetail(next)
    setVisibleRows(20)
    setSelection(null)
  }

  function save() {
    void run(async () => {
      const body = mode === 'uploaded' ? { ...file, mapping, incremental_base: incremental ? catalog?.active?.id : undefined } : mode === 'manual' ? { rows: manual } : {}
      const saved = await request<Detail & { reused?: boolean }>('', { ...body, version, source: mode, snapshot_date: mode === 'uploaded' && incremental ? catalog?.active?.snapshot_date : day || null })
      show(saved)
      setCatalog(await request<Catalog>())
      setMessage(saved.reused ? 'This file matches an existing inventory review. Active stock has not changed.' : 'Inventory review saved. Active stock has not changed.')
    })
  }

  async function switchSnapshot() {
    if (!selection) return
    const { target, expected } = selection
    setSelection(null)
    await run(async () => {
      await request('/selection', { version, snapshot_id: target, expected_snapshot_id: expected, confirmed: true })
      setCatalog(await request<Catalog>())
      setMessage(target ? 'Inventory snapshot activated.' : 'Inventory reset. Planning uses stock mapped in the sales CSV, when available.')
    })
  }

  const active = catalog?.active
  const dataset = catalog?.dataset
  return <section id="inventory-snapshots" className="panel dc-work iw-work" aria-labelledby="inventory-snapshot-title" aria-busy={busy}>
    <div className="dc-section-title"><h2 id="inventory-snapshot-title">Inventory snapshots</h2>
      <p>Manage on-hand stock separately from sales and forecasts for version {version}.</p></div>
    {error && <p className="dc-notice dc-error" role="alert">{error} <button type="button" className="dc-inline" disabled={busy}
      onClick={() => setRevision(value => value + 1)}>Refresh inventory status</button></p>}
    {message && <p className="dc-notice" role="status">{message}</p>}
    {busy && <p role="status">Working with inventory…</p>}
    {!catalog && !error && <p role="status">Loading inventory snapshots…</p>}
    {dataset && <>
      <p className="dc-notice">{active ? <><strong>{inventorySourceLabel(active.source)}</strong> · {active.snapshot_date} · {active.matched} matched
        {' · '}{active.warnings ? `${active.warnings} quality warnings` : 'Validation passed'}.
        {active.source === 'simulated' && ' Demo counts are synthetic. Do not use them to place orders.'}</>
        : 'No separate inventory snapshot is active. Planning uses any on-hand stock mapped in the sales CSV.'}</p>
      {!readOnly && <fieldset disabled={busy}>
        {mode !== 'simulated' && <p>The date defaults to the sales cutoff. Set it to when stock was actually counted.
          A dated incoming shipment can contribute to replenishment when it arrives within lead time.</p>}
        <div className="iw-controls">
          <label>Inventory input method<select value={mode} onChange={event => setMode(event.target.value as Source)}>
            <option value="uploaded">Upload actual inventory CSV</option><option value="manual">Enter stock manually</option>
            <option value="simulated">Generate DEMO inventory</option>
          </select></label>
          {mode !== 'simulated' && <label>Inventory snapshot date<input type="date" value={day} onChange={event => setDay(event.target.value)} /></label>}
          {mode === 'uploaded' && catalog?.active && catalog.active.source !== 'simulated' && <label>
        <input type="checkbox" checked={incremental} onChange={event => setIncremental(event.target.checked)} />
        Reconcile against the active snapshot on {catalog.active.snapshot_date}
      </label>}
      {mode === 'uploaded' && <label>Inventory CSV<input type="file" accept=".csv,text/csv" onChange={loadCsv} /></label>}
        </div>
      {mode === 'uploaded' && preview && <><p>{file?.name} · Confirm mappings before validation. Include one date per stock snapshot.</p>
          <div className="iw-controls">{roles.filter(([role]) => role !== 'store' || dataset.store_required).map(([role, label]) =>
            <label key={role}>Inventory {label}<select value={mapping[role] ?? ''} onChange={event => {
              const next = { ...mapping }
              if (event.target.value) next[role] = event.target.value
              else delete next[role]
              setMapping(next)
            }}><option value="">Unmapped</option>{preview.columns.map(name => <option key={name}>{name}</option>)}</select>
            {!mapping[role] && preview.candidates[role]?.length > 1 && <small>Multiple matches. Choose the correct column.</small>}</label>)}</div>
          <div className="table-scroll dc-table" tabIndex={0} role="region" aria-label="Inventory CSV preview"><table>
            <thead><tr>{preview.columns.map(column => <th scope="col" key={column}>{column}</th>)}</tr></thead>
            <tbody>{preview.rows.map((row, index) => <tr key={index}>{row.map((value, col) => <td key={col}>{value || '—'}</td>)}</tr>)}</tbody>
          </table></div></>}
        {mode === 'manual' && <><div className="iw-controls">
          <label>Inventory product and store<select value={pair} onChange={event => setPair(event.target.value)}>
            <option value="">Choose a product-store pair</option>
            {catalog.series.filter(item => !manual.some(row => pairKey(row) === pairKey(item))).map(item =>
              <option value={pairKey(item)} key={pairKey(item)}>{item.product}{item.store && ` · ${item.store}`}</option>)}
          </select></label>
          <button className="button" type="button" disabled={!pair} onClick={() => {
            const item = catalog.series.find(value => pairKey(value) === pair)
            if (item) setManual([...manual, { ...item, units: '', inbound: '', arrival: '' }])
            setPair('')
          }}>Add inventory row</button>
        </div>{manual.map(row => <div className="iw-controls iw-manual" key={pairKey(row)}>
          <strong>{row.product} {row.store}</strong>
          {(['units', 'inbound', 'arrival'] as const).map(field => <label key={field}>
            {field === 'units' ? 'On-hand units' : field === 'inbound' ? 'Incoming units' : 'Arrival date'}
            <input type={field === 'arrival' ? 'date' : 'number'} min={field !== 'arrival' ? 0 : undefined}
              step={field === 'units' ? 'any' : undefined} value={row[field]} onChange={event =>
                setManual(manual.map(item => item === row ? { ...row, [field]: event.target.value } : item))} />
          </label>)}
          <button type="button" className="button" onClick={() => setManual(manual.filter(item => item !== row))}>Remove</button>
        </div>)}</>}
        {mode === 'simulated' && <p className="dc-notice">DEMO/SIMULATED stock uses recent demand to create varied coverage. Saving a draft does not activate it or change sales.</p>}
        <button type="button" className="button dc-primary" onClick={save}
          disabled={mode === 'uploaded' ? !preview : mode === 'manual' ? !manual.length : false}>
          {mode === 'simulated' ? 'Generate demo draft' : 'Validate and save inventory draft'}
        </button>
      </fieldset>}
      {detail && <div className="iw-review">
        <h3>Inventory review · {inventorySourceLabel(detail.source)}</h3>
        <p>{detail.snapshot_date}{detail.name && ` · ${detail.name}`} · {detail.matched}/{detail.report.total} matched · {detail.errors} errors · {detail.warnings} warnings.</p>
        {(detail.report.unmatched_pairs > 0) && <p>{detail.report.unmatched_pairs} unmatched combinations. Unmatched products {detail.report.unmatched_products.join(', ') || 'none'}.
          Unmatched stores {detail.report.unmatched_stores.join(', ') || 'none'}.</p>}
        {detail.report.issues.length > 0 && <details><summary>Review quality findings</summary>
          <ul>{detail.report.issues.map((issue, index) => <li key={index}>
            {issue.severity === 'error' ? 'Error' : 'Warning'} {issue.record !== null && `· Row ${issue.record}`} · {issue.message}
          </li>)}</ul>
          {detail.errors + detail.warnings > detail.report.issues.length && <p>First {detail.report.issues.length} findings shown.</p>}
        </details>}
        {detail.rows.length > 0 && <div className="table-scroll dc-table" tabIndex={0} role="region" aria-label="Validated inventory preview"><table>
          <thead><tr>{['Product', 'Store', 'On hand', 'Incoming', 'Arrival'].map(label => <th scope="col" key={label}>{label}</th>)}</tr></thead>
          <tbody>{detail.rows.slice(0, visibleRows).map(row => <tr key={pairKey(row)}><td>{row.product}</td><td>{row.store ?? '—'}</td>
            <td>{row.units}</td><td>{row.inbound ?? '—'}</td><td>{row.arrival ?? '—'}</td></tr>)}</tbody>
        </table></div>}
        {detail.rows.length > visibleRows && <button className="button" type="button" onClick={() => setVisibleRows(visibleRows + 20)}>Show more rows</button>}
        {!readOnly && <div className="dc-actions">
          <button type="button" className="button" disabled={busy || !!detail.errors || detail.id === active?.id}
            onClick={() => setSelection({ target: detail.id, expected: active?.id ?? null })}>{active ? 'Replace active inventory' : 'Activate inventory'}</button>
          {detail.source !== 'simulated' && detail.rows.length > 0 && <button className="button" type="button" disabled={busy} onClick={() => {
            setMode('manual'); setDay(detail.snapshot_date); setPair('')
            setManual(detail.rows.map(row => ({ ...row, units: String(row.units), inbound: row.inbound?.toString() ?? '', arrival: row.arrival ?? '' })))
          }}>Copy counts to editable manual draft</button>}
        </div>}
      </div>}
      {!readOnly && active && <button className="button" type="button" disabled={busy}
        onClick={() => setSelection({ target: null, expected: active.id })}>Reset active inventory</button>}
      {selection && <div className="dc-notice" role="group" aria-label="Confirm inventory change">
        <p>{selection.target ? `Use this ${detail && inventorySourceLabel(detail.source)} snapshot for Inventory Risk and Replenishment? ` +
          'Pairs missing from this snapshot will have unavailable stock.' : 'Remove the active snapshot from both planning modules? Saved versions stay in history.'}</p>
        <div className="dc-actions"><button className="button dc-primary" type="button" disabled={busy} onClick={() => void switchSnapshot()}>Confirm inventory change</button>
          <button className="button" type="button" disabled={busy} onClick={() => setSelection(null)}>Cancel inventory change</button></div>
      </div>}
      {catalog.history.length > 0 && <details><summary>Saved inventory history</summary><ul className="iw-history">
        {catalog.history.map(item => <li key={item.id}><button type="button" className="dc-inline" disabled={busy}
          onClick={() => void run(async () => show(await request<Detail>('/' + item.id)))}>
          {inventorySourceLabel(item.source)} · {item.snapshot_date} · {item.matched} matches{item.id === active?.id ? ' · Active' : item.errors ? ' · Needs correction' : ''}
        </button></li>)}</ul>
        {catalog.next_offset !== null && <button className="button" type="button" disabled={busy} onClick={() => void run(async () => {
          const next = await request<Catalog>(`?offset=${catalog.next_offset}`)
          setCatalog({ ...next, history: [...catalog.history, ...next.history] })
        })}>Load older inventory</button>}
      </details>}
    </>}
  </section>
}
