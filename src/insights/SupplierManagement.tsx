import { CurrencySelect } from '../ui/CurrencySelect'
import { useEffect, useState, type FormEvent } from 'react'
import { LedgerReconciliation } from './LedgerReconciliation'
import { SupplierPerformance } from './SupplierPerformance'
import { supplierRequest, type Page, type Supplier, type SupplierTerm } from './supplierApi'

const blankSupplier = { code: '', name: '', archived: false }
const blankTerms = { stock_code: '', supplier_sku: '', unit: 'each', currency: '', unit_cost: '',
  pack_size: '1', minimum_order: '', max_order: '', lead_days: '', archived: false }
const numberFields = [
  ['pack_size', 'Pack size', 1, 1000000], ['minimum_order', 'Minimum order', 1, 1000000],
  ['max_order', 'Maximum order', 0, 1000000], ['lead_days', 'Quoted lead days', 1, 365],
] as const
const emptyPage = { rows: [], next_offset: null }
const message = (error: unknown) => error instanceof Error ? error.message : 'Supplier request failed.'

export function SupplierManagement({ version }: { version?: number }) {
  const [open, setOpen] = useState(false)
  const [suppliers, setSuppliers] = useState<Page<Supplier>>(emptyPage)
  const [supplierOffset, setSupplierOffset] = useState(0)
  const [supplierId, setSupplierId] = useState('')
  const [supplier, setSupplier] = useState(blankSupplier)
  const [items, setItems] = useState<Page<SupplierTerm>>(emptyPage)
  const [itemOffset, setItemOffset] = useState(0)
  const [termsId, setTermsId] = useState('')
  const [terms, setTerms] = useState(blankTerms)
  const [mapping, setMapping] = useState({ product: '', store: '', stock_code: '', create_stock_item: true })
  const [revision, setRevision] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    void supplierRequest<Page<Supplier>>('?offset=' + supplierOffset, { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setSuppliers(data) })
      .catch(cause => { if (!controller.signal.aborted) setError(message(cause)) })
    return () => controller.abort()
  }, [open, supplierOffset, revision])

  useEffect(() => {
    if (!open || !supplierId) return
    const controller = new AbortController()
    void supplierRequest<Page<SupplierTerm>>('/' + supplierId + '/items?offset=' + itemOffset, { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setItems(data) })
      .catch(cause => { if (!controller.signal.aborted) setError(message(cause)) })
    return () => controller.abort()
  }, [open, supplierId, itemOffset, revision])

  function selectSupplier(id: string) {
    const item = suppliers.rows.find(row => row.id === id)
    setSupplierId(id); setSupplier(item ?? blankSupplier); setItems(emptyPage)
    setItemOffset(0); setTermsId(''); setTerms(blankTerms)
  }

  function selectTerms(id: string) {
    const item = items.rows.find(row => row.id === id)
    setTermsId(id)
    setTerms(item ? { ...item, unit_cost: item.unit_cost ?? '', pack_size: String(item.pack_size),
      minimum_order: item.minimum_order?.toString() ?? '', max_order: item.max_order?.toString() ?? '',
      lead_days: item.lead_days?.toString() ?? '' } : blankTerms)
  }

  async function write(event: FormEvent, action: () => Promise<void>) {
    event.preventDefault()
    setBusy(true); setError(''); setNotice('')
    try { await action(); setRevision(value => value + 1) }
    catch (cause) { setError(message(cause)) }
    finally { setBusy(false) }
  }

  async function saveSupplier() {
    const { code, name, archived } = supplier
    const row = await supplierRequest<Supplier>(supplierId ? '/' + supplierId : '', {
      method: supplierId ? 'PUT' : 'POST', body: JSON.stringify({ code, name, archived }),
    })
    setNotice('Supplier saved.')
    if (!supplierId) { setItems(emptyPage); setTermsId(''); setTerms(blankTerms) }
    setSupplierId(row.id); setSupplier(row)
  }

  async function saveMapping() {
    await supplierRequest('/mappings', { method: 'POST',
      body: JSON.stringify({ ...mapping, store: mapping.store || null, version }) })
    setTerms(previous => ({ ...previous, stock_code: mapping.stock_code }))
    setNotice('Exact stock mapping saved.')
  }

  async function saveTerms() {
    const { stock_code, supplier_sku, unit, currency, unit_cost, pack_size, minimum_order, max_order, lead_days, archived } = terms
    const number = (value: string) => value === '' ? null : Number(value)
    const row = await supplierRequest<SupplierTerm>('/' + supplierId + '/items' + (termsId ? '/' + termsId : ''), {
      method: termsId ? 'PUT' : 'POST',
      body: JSON.stringify({ stock_code, supplier_sku, unit, currency, unit_cost: unit_cost || null,
        pack_size: Number(pack_size), minimum_order: number(minimum_order), max_order: number(max_order),
        lead_days: number(lead_days), archived }),
    })
    setTermsId(row.id)
    setNotice('Supplier terms saved. Existing plans keep their copied values.')
  }

  const supplierListed = suppliers.rows.some(row => row.id === supplierId)
  const termsListed = items.rows.some(row => row.id === termsId)
  return <details id="supplier-management" className="panel da-table-details" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>Supplier Management</summary>
    {open && <div className="ins-results">
      <SupplierPerformance key={version} version={version} />
      {version && <LedgerReconciliation key={`ledger-${version}`} version={version} />}
      <p className="da-panel-note">Manage quotes and exact dataset mappings. Archiving hides terms from new selections while preserving records.</p>
      {error && <p className="da-panel-note" role="alert">{error}</p>}
      {notice && <p className="da-panel-note" role="status">{notice}</p>}
      <form className="ins-class-controls" onSubmit={event => void write(event, saveSupplier)}>
        <label>Supplier record<select value={supplierId} onChange={event => selectSupplier(event.target.value)}>
          <option value="">New supplier</option>
          {supplierId && !supplierListed && <option value={supplierId}>{supplier.code}</option>}
          {suppliers.rows.map(row => <option key={row.id} value={row.id}>{row.code} · {row.name}{row.archived && ' (archived)'}</option>)}
        </select></label>
        <label>Supplier code<input required maxLength={120} value={supplier.code} onChange={event => setSupplier({ ...supplier, code: event.target.value })} /></label>
        <label>Registered supplier name<input required maxLength={200} value={supplier.name} onChange={event => setSupplier({ ...supplier, name: event.target.value })} /></label>
        {supplierId && <label><span><input className="ins-finance-check" type="checkbox" checked={supplier.archived}
          onChange={event => setSupplier({ ...supplier, archived: event.target.checked })} /> Archive supplier</span></label>}
        <button type="submit" className="button" disabled={busy}>Save supplier</button>
        <button type="button" className="da-text-button" disabled={!supplierOffset} onClick={() => setSupplierOffset(supplierOffset - 100)}>Previous suppliers</button>
        <button type="button" className="da-text-button" disabled={suppliers.next_offset === null}
          onClick={() => setSupplierOffset(suppliers.next_offset ?? 0)}>Next suppliers</button>
      </form>
      {version ? <form className="ins-class-controls" onSubmit={event => void write(event, saveMapping)}>
        <label>Mapping product ID<input required maxLength={4096} value={mapping.product}
          onChange={event => setMapping({ ...mapping, product: event.target.value })} /></label>
        <label>Mapping store ID<input maxLength={4096} value={mapping.store} placeholder="Blank for storeless series"
          onChange={event => setMapping({ ...mapping, store: event.target.value })} /></label>
        <label>Mapping stock code<input required maxLength={120} value={mapping.stock_code}
          onChange={event => setMapping({ ...mapping, stock_code: event.target.value })} /></label>
        <label>Mapping action<select value={String(mapping.create_stock_item)}
          onChange={event => setMapping({ ...mapping, create_stock_item: event.target.value === 'true' })}>
          <option value="true">Create distinct stock item</option><option value="false">Link named existing stock item</option>
        </select></label>
        <button type="submit" className="button" disabled={busy}>Save exact mapping</button>
      </form> : <p className="da-panel-note">Activate a dataset to map exact product and store IDs.</p>}
      {supplierId && <form className="ins-class-controls" onSubmit={event => void write(event, saveTerms)}>
        <label>Terms record<select value={termsId} onChange={event => selectTerms(event.target.value)}>
          <option value="">New terms</option>
          {termsId && !termsListed && <option value={termsId}>{terms.supplier_sku}</option>}
          {items.rows.map(row => <option key={row.id} value={row.id}>{row.supplier_sku} · {row.stock_code}{row.archived && ' (archived)'}</option>)}
        </select></label>
        <label>Terms stock code<input required maxLength={120} value={terms.stock_code} disabled={!!termsId}
          onChange={event => setTerms({ ...terms, stock_code: event.target.value })} /></label>
        <label>Supplier SKU<input required maxLength={120} value={terms.supplier_sku}
          onChange={event => setTerms({ ...terms, supplier_sku: event.target.value })} /></label>
        <label>Order unit<input required maxLength={20} pattern="[a-z][a-z0-9_\-]*" value={terms.unit}
          onChange={event => setTerms({ ...terms, unit: event.target.value })} /></label>
        <label>Terms currency<CurrencySelect required value={terms.currency}
          onChange={event => setTerms({ ...terms, currency: event.target.value.toUpperCase() })} /></label>
        <label>Saved quoted unit cost<input type="number" min="0" max="100000" step=".01" value={terms.unit_cost}
          onChange={event => setTerms({ ...terms, unit_cost: event.target.value })} /></label>
        {numberFields.map(([field, label, min, max]) => <label key={field}>{label}
          <input type="number" min={min} max={max} step="1" required={field === 'pack_size'} value={terms[field]}
            onChange={event => setTerms({ ...terms, [field]: event.target.value })} /></label>)}
        {termsId && <label><span><input className="ins-finance-check" type="checkbox" checked={terms.archived}
          onChange={event => setTerms({ ...terms, archived: event.target.checked })} /> Archive terms</span></label>}
        <button type="submit" className="button" disabled={busy || supplier.archived}>Save supplier terms</button>
        <button type="button" className="da-text-button" disabled={!itemOffset} onClick={() => setItemOffset(itemOffset - 100)}>Previous terms</button>
        <button type="button" className="da-text-button" disabled={items.next_offset === null}
          onClick={() => setItemOffset(items.next_offset ?? 0)}>Next terms</button>
      </form>}
    </div>}
  </details>
}
