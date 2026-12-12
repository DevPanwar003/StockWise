import { CurrencySelect } from '../ui/CurrencySelect'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { amount } from '../demand-analytics/api'

const termFields = [
  ['unit_cost', 'Quoted unit cost', 0, 100000, '.01'], ['pack_size', 'Pack size', 1, 1000000, '1'],
  ['minimum_order', 'Minimum order', 1, 1000000, '1'], ['max_order', 'Maximum order', 0, 1000000, '1'],
  ['lead', 'Quoted lead days', 1, 365, '1'],
] as const
type Quote = { id: number; supplier: string } & Partial<Record<typeof termFields[number][0], string>>
type Report = {
  currency: string; quantity: number; lowest_quoted_suppliers: string[]; recommendation: string
  actual_purchase_cost: { reason: string }; delivery: { reason: string }
  rows: { supplier: string; unit_cost_cents: number | null; order_cost_cents: number | null;
    quoted_lead_days: number | null; comparable: boolean; risks: string[] }[]
}

export function SupplierComparison({ version, product, store, category, onCompared }: {
  version: number; product: string; store: string | null; category?: string; onCompared?: (payload: object) => void
}) {
  const [currency, setCurrency] = useState('')
  const [quantity, setQuantity] = useState('')
  const [deadline, setDeadline] = useState('')
  const [quotes, setQuotes] = useState<Quote[]>([{ id: 1, supplier: '' }, { id: 2, supplier: '' }])
  const next = useRef(3)
  const pending = useRef<AbortController | null>(null)
  const [result, setResult] = useState<Report | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  useEffect(() => () => pending.current?.abort(), [])

  function reset() {
    pending.current?.abort()
    setResult(null); setError(''); setLoading(false)
  }

  function edit(id: number, field: string, value: string) {
    reset()
    setQuotes(quotes.map(quote => quote.id === id ? { ...quote, [field]: value } : quote))
  }

  async function compare(event: FormEvent) {
    event.preventDefault()
    reset()
    const controller = new AbortController()
    pending.current = controller
    setLoading(true)
    try {
      const scenario = { version, product, store, category, currency, quantity, required_days: deadline || undefined,
          quotes: quotes.map(quote => ({
            supplier: quote.supplier, quoted_lead_days: quote.lead || undefined,
            terms: { product, store, unit_cost: quote.unit_cost || undefined, pack_size: quote.pack_size || undefined,
              minimum_order: quote.minimum_order || undefined, max_order: quote.max_order || undefined },
          })) }
      const response = await fetch('/api/insights/supplier-comparison', {
        method: 'POST', signal: controller.signal, headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(scenario),
      })
      const data = await response.json()
      if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : data.detail?.[0]?.msg ?? 'Comparison could not be calculated.')
      if (!controller.signal.aborted) { setResult(data as Report); onCompared?.(scenario) }
    } catch (cause) {
      if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : 'Comparison could not be calculated.')
    } finally {
      if (!controller.signal.aborted) setLoading(false)
    }
  }

  return <details className="da-table-details">
    <summary>Supplier quote comparison</summary>
    <p className="da-panel-note">Delivery reliability, lead-time variability and actual purchase costs are unavailable. This workspace has scheduled inbound, but lacks supplier-linked orders, confirmed receipts and invoices.</p>
    <p className="da-panel-note">Compare entered quotes for the same product, store, quantity and currency. Totals exclude freight, taxes and fees. Quotes remain in this panel and leave purchase plans intact.</p>
    <form onSubmit={compare}>
      <div className="ins-class-controls">
        <label>Currency code<CurrencySelect required value={currency}
          onChange={event => { reset(); setCurrency(event.target.value.toUpperCase()) }} /></label>
        <label>Requested units<input required type="number" min={1} max={1000000} step="1" value={quantity}
          onChange={event => { reset(); setQuantity(event.target.value) }} /></label>
        <label>Required delivery days<input type="number" min={1} max={365} step="1" value={deadline}
          onChange={event => { reset(); setDeadline(event.target.value) }} /></label>
      </div>
      {quotes.map((quote, i) => <fieldset key={quote.id} className="ins-class-controls">
        <legend>Quote {i + 1}</legend>
        <label>Supplier name<input required maxLength={120} value={quote.supplier}
          onChange={event => edit(quote.id, 'supplier', event.target.value)} /></label>
        {termFields.map(([field, label, min, max, step]) => <label key={field}>{label}
          <input type="number" min={min} max={max} step={step} value={quote[field] ?? ''}
            onChange={event => edit(quote.id, field, event.target.value)} /></label>)}
        {quotes.length > 1 && <button type="button" className="da-text-button" onClick={() => {
          reset(); setQuotes(quotes.filter(item => item.id !== quote.id))
        }}>Remove quote {i + 1}</button>}
      </fieldset>)}
      <div className="ins-class-controls">
        <button type="button" className="da-text-button" disabled={quotes.length >= 10} onClick={() => {
          reset(); setQuotes([...quotes, { id: next.current++, supplier: '' }])
        }}>Add quote</button>
        <button type="submit" className="button" disabled={loading}>Compare quotes</button>
      </div>
    </form>
    {loading && <p className="da-panel-note" role="status">Comparing quoted terms…</p>}
    {error && <p className="da-panel-note" role="alert">{error}</p>}
    {result && <>
      <p className="da-panel-note">{result.quantity} requested units · {result.currency}.
        {result.lowest_quoted_suppliers.length > 0 && ' Lowest comparable quote: ' + result.lowest_quoted_suppliers.join(', ') + '.'}
        {' '}{result.recommendation}</p>
      <div className="table-scroll da-table ins-table" role="region" aria-label="Supplier quote results" tabIndex={0}>
        <table><thead><tr><th scope="col">Supplier</th><th scope="col">Quoted unit cost</th><th scope="col">Quoted total</th>
          <th scope="col">Quoted lead days</th><th scope="col">Evidence and risks</th></tr></thead>
          <tbody>{result.rows.map(row => <tr key={row.supplier}><th scope="row">{row.supplier}</th>
            <td>{row.unit_cost_cents === null ? '—' : amount(row.unit_cost_cents / 100)}</td>
            <td>{row.order_cost_cents === null ? '—' : amount(row.order_cost_cents / 100)}</td>
            <td>{row.quoted_lead_days ?? '—'}</td><td>{row.risks.join(' ') || 'Comparable quote'}</td></tr>)}</tbody>
        </table>
      </div>
    </>}
  </details>
}
