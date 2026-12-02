import { useEffect, useRef, useState, type FormEvent } from 'react'

type OrderLine = { id: string; product: string; store: string | null; outstanding_quantity: number }
type Order = { id: string; status: string; lines: OrderLine[] }
type Receipt = {
  id: string; delivery_reference: string; actual_date: string; status: 'draft' | 'posted'; revision: number
  corrects_id: string | null; reason: string | null
  lines: { order_line_id: string; quantity: number }[]
}
type ReceiptPage = { rows: Receipt[]; next_offset: number | null }
const empty = { rows: [], next_offset: null }
const today = () => new Date().toISOString().slice(0, 10)

async function send<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch('/api/purchase-orders/' + path, {
    ...options, headers: options?.body ? { 'Content-Type': 'application/json' } : undefined,
  })
  const data = await response.json()
  if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : data.detail?.[0]?.msg ?? 'Receipt request failed.')
  return data as T
}

export function GoodsReceipts({ order, onChanged }: { order: Order; onChanged: () => void }) {
  const [open, setOpen] = useState(false)
  const [page, setPage] = useState<ReceiptPage>(empty)
  const [offset, setOffset] = useState(0)
  const [revision, refresh] = useState(0)
  const [mode, setMode] = useState<'new' | 'edit' | 'correct'>()
  const [target, setTarget] = useState<Receipt | null>(null)
  const [confirm, setConfirm] = useState<Receipt | null>(null)
  const [reference, setReference] = useState('')
  const [actual, setActual] = useState(today)
  const [reason, setReason] = useState('')
  const [quantities, setQuantities] = useState<Record<string, string>>({})
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const requestKey = useRef<{ hash: string; id: string } | null>(null)
  const path = order.id + '/receipts'
  const acceptsDelivery = order.status === 'issued' || order.status === 'partially_received'

  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    setLoading(true)
    void send<ReceiptPage>(path + '?offset=' + offset, { signal: controller.signal })
      .then(result => { if (!controller.signal.aborted) setPage(result) })
      .catch(cause => { if (!controller.signal.aborted) setError(cause.message) })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [open, path, offset, revision])

  function start(action: 'new' | 'edit' | 'correct', receipt: Receipt | null = null) {
    setMode(action); setTarget(receipt); setConfirm(null); setError(''); setReason('')
    setReference(action === 'edit' ? receipt?.delivery_reference ?? '' : '')
    setActual(action === 'edit' ? receipt?.actual_date ?? today() : today())
    setQuantities(action === 'edit' ? Object.fromEntries((receipt?.lines ?? []).map(line => [line.order_line_id, String(line.quantity)])) : {})
  }

  async function write(destination: string, method: string, data: object) {
    setBusy(true); setError('')
    try {
      const hash = JSON.stringify([destination, method, data])
      if (requestKey.current?.hash !== hash) requestKey.current = { hash, id: crypto.randomUUID() }
      await send<Receipt>(destination, { method, body: JSON.stringify({ ...data, request_id: requestKey.current.id }) })
      setMode(undefined); setConfirm(null); setOffset(0); refresh(value => value + 1); onChanged()
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Receipt request failed.') }
    finally { setBusy(false) }
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    const lines = Object.entries(quantities).filter(([, value]) => value !== '')
      .map(([order_line_id, value]) => ({ order_line_id, quantity: Number(value) }))
    const data = { delivery_reference: reference, actual_date: actual, lines }
    if (mode === 'correct' && target) await write(path + '/' + target.id + '/correct', 'POST', { ...data, reason })
    else if (mode === 'edit' && target) await write(path + '/' + target.id, 'PUT', { ...data, expected_revision: target.revision })
    else await write(path, 'POST', data)
  }

  const visibleLines = mode === 'correct'
    ? order.lines.filter(line => target?.lines.some(received => received.order_line_id === line.id)) : order.lines
  const labels = new Map(order.lines.map(line => [line.id, line.product + (line.store === null ? '' : ' · ' + line.store)]))
  return <details className="da-table-details" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>Goods Receipts</summary>
    {open && <>
      <p className="da-panel-note">Post confirmed deliveries as movements. The active inventory snapshot continues to supply on-hand stock.</p>
      {error && <p className="da-panel-note" role="alert">{error}</p>}
      {loading && <p className="da-panel-note" role="status">Loading receipts…</p>}
      {acceptsDelivery && <button type="button" className="button" disabled={busy} onClick={() => start('new')}>New receipt draft</button>}
      {mode && <form aria-label="Goods receipt form" className="ins-class-controls" onSubmit={submit}>
        <fieldset disabled={busy}>
          <legend>{mode === 'correct' ? 'Post a compensating correction' : 'Record delivery evidence'}</legend>
          <label>Delivery reference<input required maxLength={120} value={reference} onChange={event => setReference(event.target.value)} /></label>
          <label>Actual receipt date<input required type="date" max={today()} value={actual} onChange={event => setActual(event.target.value)} /></label>
          {visibleLines.map(line => <label key={line.id}>Receipt quantity for {labels.get(line.id)}
            <input type="number" min={1} max={mode === 'correct'
              ? target?.lines.find(item => item.order_line_id === line.id)?.quantity
              : line.outstanding_quantity} step="1" value={quantities[line.id] ?? ''}
              onChange={event => setQuantities({ ...quantities, [line.id]: event.target.value })} /></label>)}
          {mode === 'correct' && <label>Correction reason<input required maxLength={500} value={reason}
            onChange={event => setReason(event.target.value)} /></label>}
          <button type="submit" className="button">{mode === 'correct' ? 'Confirm correction posting' : 'Save receipt draft'}</button>
          <button type="button" className="da-text-button" onClick={() => setMode(undefined)}>Close receipt form</button>
        </fieldset>
      </form>}
      {!page.rows.length && !loading && <p className="da-panel-note">No receipts recorded.</p>}
      {page.rows.map(receipt => <section key={receipt.id} aria-label={'Receipt ' + receipt.delivery_reference}>
        <h4>{receipt.delivery_reference} · {receipt.status}</h4>
        <p>{receipt.actual_date}{receipt.corrects_id ? ' · Correction · ' + receipt.reason : ''}</p>
        <ul>{receipt.lines.map(line => <li key={line.order_line_id}>{labels.get(line.order_line_id)} · {line.quantity} units</li>)}</ul>
        {receipt.status === 'draft' && acceptsDelivery && <>
          <button type="button" className="da-text-button" disabled={busy} onClick={() => start('edit', receipt)}>Edit receipt draft</button>
          <button type="button" className="button" disabled={busy} onClick={() => { setMode(undefined); setConfirm(receipt) }}>Post goods receipt</button>
        </>}
        {receipt.status === 'posted' && !receipt.corrects_id && <button type="button" className="da-text-button" disabled={busy}
          onClick={() => start('correct', receipt)}>Correct posted receipt</button>}
        {confirm?.id === receipt.id && <div role="group" aria-label="Confirm goods receipt posting">
          <p>Posting freezes the receipt and records movements once.</p>
          <button type="button" className="button" disabled={busy} onClick={() => void write(
            path + '/' + receipt.id + '/post', 'POST', { expected_revision: receipt.revision })}>Confirm receipt posting</button>
          <button type="button" className="da-text-button" onClick={() => setConfirm(null)}>Keep receipt draft</button>
        </div>}
      </section>)}
      <button type="button" className="da-text-button" disabled={!offset || busy} onClick={() => setOffset(offset - 50)}>Previous receipts</button>
      <button type="button" className="da-text-button" disabled={page.next_offset === null || busy}
        onClick={() => setOffset(page.next_offset ?? 0)}>Next receipts</button>
    </>}
  </details>
}
