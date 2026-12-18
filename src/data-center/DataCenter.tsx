import { Link } from 'react-router-dom'
import { ImportTemplates } from '../PilotGuide'
import { formatTimestamp } from '../ui/format'
import { useEffect, useRef, useState, type ChangeEvent, type DragEvent } from 'react'
import { useLocation } from 'react-router-dom'
import { Check, ChevronLeft, Database, FileSpreadsheet, FileUp, ListChecks, ScanLine } from 'lucide-react'
import { useReadOnly } from '../capabilities'
import { activateDataset, fields, listVersions, loadDataset, remapDataset, uploadCsv, validateDataset, type Catalog, type Dataset, type Mapping, type Version } from './api'
import { MappingPanel } from './MappingPanel'
import { IntegrationWorkspace } from './IntegrationWorkspace'
import { InventoryWorkspace } from './InventoryWorkspace'
import { QualityReport, number } from './QualityReport'
import './data-center.css'

const steps = [
  { name: 'Upload', icon: FileUp },
  { name: 'Map columns', icon: ScanLine },
  { name: 'Review quality', icon: ListChecks },
  { name: 'Confirm', icon: Check },
] as const
type Step = 0 | 1 | 2 | 3

function formatSize(bytes: number) {
  if (bytes < 1024) return number(bytes) + ' bytes'
  if (bytes < 1024 * 1024) return number(Math.round(bytes / 1024)) + ' KiB'
  return new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 }).format(bytes / 1024 / 1024) + ' MiB'
}

function versionState(version: Version) {
  if (version.is_active) return 'Active'
  return { draft: 'Draft', reviewed: 'Validated', confirmed: 'Previous' }[version.status]
}

function VersionHistory({ catalog, loading, error, disabled, onRetry, onMore, onOpen }: {
  catalog: Catalog | null; loading: boolean; error: string; disabled: boolean;
  onRetry: () => void; onMore: () => void; onOpen: (id: string) => void;
}) {
  return <section className="panel dc-history" aria-labelledby="history-heading">
    <div className="dc-section-title"><h2 id="history-heading">Dataset versions</h2><p>Your uploads and their activation status.</p></div>
    {error && <div className="dc-notice dc-error" role="alert">{error} <button className="dc-inline" type="button" disabled={loading || disabled} onClick={onRetry}>Retry list</button></div>}
    {!catalog && loading && <p role="status">Loading dataset versions…</p>}
    {catalog?.versions.length === 0 && <p className="dc-muted">Uploaded CSVs will appear here.</p>}
    {catalog && catalog.versions.length > 0 && <>
      <div className="table-scroll dc-table" tabIndex={0} role="region" aria-label="Dataset versions table">
        <table>
          <thead><tr><th scope="col">Version</th><th scope="col">File</th><th scope="col">Status</th><th scope="col">Rows</th><th scope="col">Uploaded</th><th scope="col">Action</th></tr></thead>
          <tbody>{catalog.versions.map(version => <tr key={version.id}>
            <th scope="row">v{version.version}</th><td>{version.filename}</td>
            <td><span className={version.is_active ? 'dc-pill dc-positive' : 'dc-pill'}>{versionState(version)}</span></td>
            <td>{version.row_count === null ? '—' : number(version.row_count)}</td>
            <td>{formatTimestamp(version.uploaded_at, true)}</td>
            <td><button type="button" className="dc-inline" disabled={disabled} onClick={() => onOpen(version.id)}
              aria-label={`Open version ${version.version}`}>Open</button></td>
          </tr>)}</tbody>
        </table>
      </div>
      {catalog.next_offset !== null && <button type="button" className="button" disabled={loading || disabled} onClick={onMore}>{loading ? 'Loading…' : 'Load older versions'}</button>}
    </>}
  </section>
}

export default function DataCenter() {
  const readOnly = useReadOnly()
  const { hash } = useLocation()
  const [step, setStep] = useState<Step>(0)
  const [dataset, setDataset] = useState<Dataset | null>(null)
  const [mapping, setMapping] = useState<Mapping>({})
  const [catalog, setCatalog] = useState<Catalog | null>(null)
  const [catalogLoading, setCatalogLoading] = useState(true)
  const [catalogError, setCatalogError] = useState('')
  const [busy, setBusy] = useState<'upload' | 'validate' | 'activate' | 'open' | null>(null)
  const [error, setError] = useState('')
  const [progress, setProgress] = useState(0)
  const [dragging, setDragging] = useState(false)
  const [acknowledged, setAcknowledged] = useState(false)
  const [activated, setActivated] = useState(false)
  const working = useRef(false)
  const fileInput = useRef<HTMLInputElement>(null)
  const workArea = useRef<HTMLElement>(null)

  async function refresh(offset = 0, signal?: AbortSignal) {
    setCatalogLoading(true)
    setCatalogError('')
    try {
      const result = await listVersions(offset, signal)
      setCatalog(previous => offset && previous ? { ...result, versions: [...previous.versions, ...result.versions] } : result)
    } catch (failure) {
      if (!signal?.aborted) setCatalogError(failure instanceof Error ? failure.message : 'Could not load versions.')
    } finally {
      if (!signal?.aborted) setCatalogLoading(false)
    }
  }

  useEffect(() => {
    const controller = new AbortController()
    void refresh(0, controller.signal)
    return () => controller.abort()
  }, [])

  function move(next: Step) {
    setError('')
    setStep(next)
    workArea.current?.focus()
  }

  async function run(operation: NonNullable<typeof busy>, action: () => Promise<void>) {
    if (working.current) return
    working.current = true
    setError('')
    setBusy(operation)
    try {
      await action()
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Something went wrong. Try again.')
    } finally {
      working.current = false
      setBusy(null)
    }
  }

  function useDataset(next: Dataset, nextStep: Step) {
    setDataset(next)
    setMapping(next.mapping ?? next.preview.suggested_mapping)
    setAcknowledged(false)
    setActivated(false)
    move(nextStep)
  }

  async function startUpload(file: File) {
    await run('upload', async () => {
      if (!file.name.toLowerCase().endsWith('.csv')) throw new Error('Choose a .csv file.')
      if (!file.size) throw new Error('The CSV is empty.')
      if (catalog && file.size > catalog.max_upload_bytes) {
        throw new Error(`The CSV exceeds the ${formatSize(catalog.max_upload_bytes)} upload limit.`)
      }
      setProgress(0)
      const uploaded = await uploadCsv(file, setProgress)
      useDataset(uploaded, uploaded.report ? 2 : 1)
      await refresh()
    })
  }

  function chooseFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (file) void startUpload(file)
  }

  function dropFile(event: DragEvent<HTMLElement>) {
    event.preventDefault()
    setDragging(false)
    if (working.current) return
    const files = event.dataTransfer.files
    if (files.length !== 1) setError('Drop one CSV file at a time.')
    else void startUpload(files[0])
  }

  function newUpload() {
    setDataset(null)
    setMapping({})
    setActivated(false)
    setAcknowledged(false)
    move(0)
  }

  function check() {
    if (!dataset) return
    void run('validate', async () => {
      const missing = fields.filter(field => field.required && !mapping[field.key])
      if (missing.length) throw new Error(`Map the required fields: ${missing.map(field => field.name).join(', ')}.`)
      const columns = Object.values(mapping)
      if (new Set(columns).size !== columns.length) throw new Error('Use each source column for only one field.')
      useDataset(await validateDataset(dataset.id, mapping), 2)
      await refresh()
    })
  }

  function open(id: string) {
    void run('open', async () => {
      const saved = await loadDataset(id)
      useDataset(saved, saved.report ? 2 : 1)
    })
  }

  function confirm() {
    if (!dataset?.report_id) return
    const reportId = dataset.report_id
    void run('activate', async () => {
      const activeDataset = await activateDataset(dataset.id, reportId, acknowledged)
      setDataset(activeDataset)
      setCatalog(previous => previous && {
        ...previous,
        active: activeDataset,
        versions: previous.versions.map(version => version.id === activeDataset.id ? activeDataset : { ...version, is_active: false }),
      })
      setActivated(true)
      await refresh()
    })
  }

  const report = dataset?.report
  const confirmed = dataset?.status === 'confirmed'
  const active = catalog?.active
  useEffect(() => {
    if (active && hash === '#inventory-snapshots') document.getElementById('inventory-snapshots')?.scrollIntoView()
  }, [active, hash])
  return <div className="data-center">
    <div className="overview-head dc-page-head">
      <div><h1>Data Center</h1><p>Upload a retail CSV, review its quality, and choose the active version.</p></div>
      {active
        ? <button className="dc-active" type="button" disabled={Boolean(busy)} onClick={() => open(active.id)}>
          <Database size={16} aria-hidden /><span><strong>Active version · v{active.version}</strong><small>{active.filename}</small></span>
        </button>
        : <span className="dc-pill">{catalog ? 'No active dataset' : catalogLoading ? 'Checking dataset status…' : 'Dataset status unavailable'}</span>}
    </div>
    {!readOnly && <section className="panel dc-work" aria-label="First import checklist">
      <h2>Set up your first planning item</h2>
      <p>Activate sales first. Then add a dated inventory count, map a stock item and save a supplier quote for the same product and store.</p>
      <ImportTemplates />
      {active && <p><a className="workflow-link" href="#inventory-snapshots">Add inventory counts</a>{' · '}
        <a className="workflow-link" href="#business-imports">Import product mappings and quotes</a>{' · '}
        <Link className="workflow-link" to="/model-lab">Train a model</Link></p>}
    </section>}
    {active && <a className="dc-inline" href="#inventory-snapshots">Manage inventory snapshots</a>}
    {!readOnly && <ol className="dc-steps" aria-label="Upload progress">
      {steps.map(({ name, icon: Icon }, index) => <li key={name} aria-current={index === step ? 'step' : undefined}
        className={index <= step ? 'dc-step-on' : undefined}>
        <span>{index < step ? <Check size={17} aria-hidden /> : <Icon size={17} aria-hidden />}</span>
        <strong>{name}</strong>
      </li>)}
    </ol>}

    <section ref={workArea} tabIndex={-1} className="panel dc-work" aria-label="Dataset workspace" aria-busy={Boolean(busy)}>
      {dataset && <div className="dc-current">
        <FileSpreadsheet size={17} aria-hidden /><strong>{dataset.filename}</strong><span>v{dataset.version} · {formatSize(dataset.bytes)}</span>
        {!readOnly && <button type="button" className="dc-inline" disabled={Boolean(busy)} onClick={newUpload}>Start a new upload</button>}
      </div>}
      {error && <p className="dc-notice dc-error" role="alert">{error}</p>}

      {step === 0 && readOnly && <p>Open an active dataset or a saved version below to inspect its quality report.</p>}
      {step === 0 && !readOnly && <>
        <div className="dc-section-title"><h2>Upload a dataset</h2><p>Use a UTF-8, comma-separated CSV with a header row.</p></div>
        <div className={`dc-drop ${dragging ? 'dc-dragging' : ''}`}
          onDragOver={event => { event.preventDefault(); if (!working.current) setDragging(true) }}
          onDragLeave={event => { if (!(event.relatedTarget instanceof Node) || !event.currentTarget.contains(event.relatedTarget)) setDragging(false) }}
          onDrop={dropFile}>
          <span className="dc-upload-icon"><FileUp size={26} aria-hidden /></span>
          <h3>Drag and drop your CSV here</h3>
          <p>{catalog ? `CSV files up to ${formatSize(catalog.max_upload_bytes)}` : 'One CSV file per upload'}</p>
          <input className="sr-only" tabIndex={-1} ref={fileInput} type="file" accept=".csv,text/csv" aria-label="CSV file" onChange={chooseFile} />
          <button type="button" className="button dc-primary" disabled={Boolean(busy)} onClick={() => fileInput.current?.click()}>Choose CSV file</button>
          {busy === 'upload' && <div className="dc-progress">
            <progress aria-label="Upload progress" max={100} value={progress} />
            <p role="status">{progress === 100 ? 'Reading the CSV preview…' : `Uploading · ${progress}%`}</p>
          </div>}
        </div>
        <p className="dc-footnote">Required fields: a date, a product identifier, and units sold. The source CSV stays unchanged.</p>
      </>}

      {dataset?.reused && <p role="status">This CSV matches an existing version. No new version was created or activated.</p>}
      {step === 1 && dataset && readOnly && <p>This version has no saved quality report.</p>}
      {step === 1 && dataset && !readOnly && <>
        {dataset.incremental_base && <p>Incremental sales inherit the column mapping from version {dataset.incremental_base}.</p>}
        <MappingPanel mapping={mapping} preview={dataset.preview} disabled={Boolean(busy || dataset.incremental_base)} onChange={setMapping} />
        <div className="dc-actions"><button type="button" className="button dc-primary" disabled={Boolean(busy)} onClick={check}>
          {busy === 'validate' ? 'Profiling the full CSV…' : 'Validate and profile'}
        </button></div>
      </>}

      {step === 2 && report && <>
        <p className="dc-footnote">{dataset?.mapping?.inventory
          ? `On-hand stock mapped to ${dataset.mapping.inventory}.`
          : 'No on-hand stock column is mapped for this version.'}</p>
        <QualityReport key={dataset?.report_id} report={report} />
        <div className="dc-actions">
          {!readOnly && !confirmed && <button type="button" className="button" disabled={Boolean(busy)} onClick={() => move(1)}><ChevronLeft size={16} aria-hidden /> Edit mapping</button>}
          {!readOnly && confirmed && <button type="button" className="button" disabled={Boolean(busy)} onClick={() => void run('open', async () => {
            useDataset(await remapDataset(dataset.id), 1)
            await refresh()
          })}>Remap as new version</button>}
          {!readOnly && !dataset?.is_active && <button type="button" className="button dc-primary" disabled={Boolean(busy) || report.usable_rows === 0} onClick={() => move(3)}>Review activation</button>}
        </div>
        {report.usable_rows === 0 && <p className="dc-footnote">Activation requires at least one valid record. Edit the mapping or upload a corrected CSV.</p>}
      </>}

      {step === 3 && !readOnly && report && (activated
        ? <div role="status" className="dc-success"><span className="dc-upload-icon"><Check size={25} aria-hidden /></span>
          <h2>Dataset activated</h2><p>Version {dataset?.version} is now active in Data Center.</p>
          <button className="button" type="button" onClick={() => move(2)}>View quality report</button>
        </div>
        : <>
          <div className="dc-section-title"><h2>Confirm dataset</h2><p>Activating this version switches the workspace dataset. Previous versions remain in history.</p></div>
          <div className="dc-notice">
            <strong>Keep the uploaded records</strong>
            <p>All {number(report.row_count)} records remain in the version. Invalid mapped fields are blank in the normalized copy and preserved in the original CSV. Duplicate records and unusual values remain available for review.</p>
            <p>To correct values or remove duplicates before activation, edit the source CSV and upload it as a new version.</p>
            <a className="dc-inline" href={`/api/datasets/${dataset?.id}/original`}>Download original CSV</a>
          </div>
          {report.issues.length > 0 && <label className="dc-ack">
            <input type="checkbox" checked={acknowledged} onChange={event => setAcknowledged(event.target.checked)} disabled={Boolean(busy)} />
            I reviewed the quality findings and want to keep the records as uploaded.
          </label>}
          <div className="dc-actions">
            <button className="button" type="button" disabled={Boolean(busy)} onClick={() => move(2)}><ChevronLeft size={16} aria-hidden /> Back to report</button>
            <button className="button dc-primary" type="button" disabled={Boolean(busy) || (report.issues.length > 0 && !acknowledged)} onClick={confirm}>
              {busy === 'activate' ? 'Activating…' : 'Confirm and activate'}
            </button>
          </div>
        </>)}
    </section>
    <VersionHistory catalog={catalog} loading={catalogLoading} error={catalogError} disabled={Boolean(busy)}
      onRetry={() => void refresh()} onMore={() => { if (catalog?.next_offset != null) void refresh(catalog.next_offset) }} onOpen={open} />
    {active && !readOnly && <IntegrationWorkspace key={active.version} version={active.version}
      onSalesDraft={draft => { useDataset(draft, draft.report ? 2 : 1); void refresh() }} />}
    {active && <InventoryWorkspace key={active.version} version={active.version} />}
  </div>
}





