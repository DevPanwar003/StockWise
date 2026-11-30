import { useEffect, useRef, useState } from 'react'
import { X } from 'lucide-react'
import { amount, display, loadRecords, units, type Dataset, type Filters, type Records } from './api'
import { Panel } from './Charts'

export interface Window { start?: string; end?: string }

export function RecordInspector({ dataset, filters, window, onClose }: {
  dataset: Dataset; filters: Filters; window: Window; onClose: () => void
}) {
  const [result, setResult] = useState<Records | null>(null)
  const [offset, setOffset] = useState(0)
  const [retry, setRetry] = useState(0)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const target = useRef<HTMLDivElement>(null)

  useEffect(() => { target.current?.focus() }, [])
  useEffect(() => {
    const controller = new AbortController()
    void loadRecords(filters, dataset.version, offset, window.start, window.end, controller.signal)
      .then(data => { if (!controller.signal.aborted) setResult(data) })
      .catch((failure: Error) => { if (!controller.signal.aborted) setError(failure.message) })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [dataset.version, filters, offset, window.start, window.end, retry])

  function page(next: number) {
    setLoading(true)
    setOffset(next)
  }

  const range = window.start ? (window.end && window.end !== window.start ? `${window.start} to ${window.end}` : window.start) : 'Entire filtered selection'
  return <div ref={target} tabIndex={-1} className="da-record-inspector">
    <Panel id="da-records" title="Source records" subtitle={`${range} · record numbers refer to the original CSV`} action={
      <button type="button" className="icon-button" aria-label="Close records" onClick={onClose}><X size={18} /></button>
    }>
      {loading && <p className="da-panel-note" role="status">Loading source records…</p>}
      {error && <p className="da-panel-note" role="alert">{error} <button type="button" className="da-text-button"
        onClick={() => { setError(''); setLoading(true); setRetry(attempt => attempt + 1) }}>Retry</button></p>}
      {!loading && !error && result && (result.total ? <>
        <div className="table-scroll da-table" role="region" aria-label="Source records table" tabIndex={0}>
          <table><thead><tr><th scope="col">CSV record</th><th scope="col">Date</th><th scope="col">Product</th><th scope="col">Units</th>
            {dataset.store_mapped && <th scope="col">Store</th>}{dataset.category_mapped && <th scope="col">Category</th>}
            {dataset.price_mapped && <><th scope="col">Unit price</th><th scope="col">Revenue</th></>}</tr></thead>
            <tbody>{result.rows.map(row => <tr key={row.record}><th scope="row">{row.record}</th><td>{row.date}</td><td>{row.product}</td><td>{units(row.units)}</td>
              {dataset.store_mapped && <td>{row.store ?? '—'}</td>}{dataset.category_mapped && <td>{row.category ?? '—'}</td>}
              {dataset.price_mapped && <><td>{display(row.price, units)}</td><td>{display(row.revenue, amount)}</td></>}</tr>)}</tbody>
          </table>
        </div>
        <div className="da-pager">
          <button className="button" type="button" disabled={offset === 0} onClick={() => page(offset - 25)}>Previous records</button>
          <span>{units(offset + 1)}–{units(offset + result.rows.length)} of {units(result.total)}</span>
          <button className="button" type="button" disabled={offset + result.rows.length >= result.total} onClick={() => page(offset + 25)}>Next records</button>
        </div>
      </> : <p className="da-panel-note">No source records match this period and filter selection.</p>)}
    </Panel>
  </div>
}

