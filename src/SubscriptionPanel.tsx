import { formatCurrency } from './ui/format'
import { CurrencySelect } from './ui/CurrencySelect'
import { useEffect, useState, type FormEvent } from 'react'
import { formatValue } from './ui/format'

type Metric = 'stores' | 'products' | 'users' | 'dataset_rows' | 'training_jobs' | 'storage_bytes' | 'scheduled_reports'
type Bill = { id: string; reference: string; amount: string; currency: string; period_start: string; period_end: string; payment_status: 'unconfirmed' | 'operator_confirmed' }
type View = {
  subscription: { plan: string | null; state: string; configured_state: string; revision: number; valid_until: string | null }
  usage: Record<Metric, number | null>
  limits: (Record<Metric, number> & { training: boolean; reporting: boolean; planning: boolean }) | null
  plans: string[]
  can_manage: boolean
  billing: Bill[]
}

const endpoint = '/api/subscription'
const metrics: [Metric, string][] = [
  ['stores', 'Stores in active dataset'], ['products', 'Products in active dataset'], ['users', 'Enabled users'],
  ['dataset_rows', 'Rows in active dataset'], ['training_jobs', 'Training jobs this UTC month'],
  ['storage_bytes', 'Original CSV storage'], ['scheduled_reports', 'Enabled report schedules'],
]
const title = (value: string) => value.slice(0, 1).toUpperCase() + value.slice(1)

function display(key: Metric, value: number | null) {
  if (value === null || value === undefined) return 'Unavailable'
  return key === 'storage_bytes' ? formatValue(value / 1024 ** 2) + ' MiB' : formatValue(value)
}

export function SubscriptionPanel({ owner }: { owner: boolean }) {
  const [view, setView] = useState<View | null>(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [toConfirm, setToConfirm] = useState<string | null>(null)

  async function load(signal?: AbortSignal) {
    try {
      const response = await fetch(endpoint, { signal })
      if (!response.ok) throw new Error()
      setView(await response.json())
    } catch {
      if (!signal?.aborted) setError('Subscription information is unavailable.')
    }
  }

  useEffect(() => {
    const controller = new AbortController()
    void load(controller.signal)
    return () => controller.abort()
  }, [])

  async function mutate(path: string, method: string, body?: object) {
    setBusy(true); setError(''); setNotice('')
    try {
      const response = await fetch(endpoint + path, { method, body: body && JSON.stringify(body),
        headers: body ? { 'Content-Type': 'application/json' } : undefined })
      if (!response.ok) {
        const failure = await response.json()
        throw new Error(typeof failure.detail === 'string' ? failure.detail : 'Review the entered values and try again.')
      }
      setToConfirm(null)
      await load()
      setNotice('Saved.')
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'The change could not be saved.')
    } finally { setBusy(false) }
  }

  function subscription(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    void mutate('', 'PUT', { expected_revision: view?.subscription.revision, plan: fields.get('plan'),
      state: fields.get('state'), valid_until: fields.get('valid_until') || null })
  }

  function bill(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    void mutate('/billing', 'POST', Object.fromEntries(new FormData(event.currentTarget)))
  }

  return <section className="panel settings-panel" aria-labelledby="subscription-heading">
    <h2 id="subscription-heading">Subscription and usage</h2>
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {!view && !error && <p role="status">Loading subscription…</p>}
    {view && <>
      <p>{view.subscription.plan ? title(view.subscription.plan) : 'No commercial plan assigned'} · {title(view.subscription.state)}
        {view.subscription.valid_until && ' · UTC access end ' + view.subscription.valid_until}</p>
      {['expired', 'suspended'].includes(view.subscription.state) && <p role="status">Existing records and authorized exports remain available. Contact your operator to resume restricted features.</p>}
      <dl className="settings-details">
        {metrics.map(([key, label]) => {
          const limit = view.limits?.[key]
          const value = view.usage[key]
          return <div key={key}><dt>{label}</dt><dd>{display(key, value)}
            {limit !== undefined && ' of ' + display(key, limit)}
            {limit !== undefined && value !== null && value >= limit && ' · At or above limit'}</dd></div>
        })}
      </dl>
      {view.limits && <p>Plan features · {(['training', 'reporting', 'planning'] as const).map(feature =>
        title(feature) + (view.limits?.[feature] ? ' included' : ' unavailable')).join(' · ')}</p>}
      {view.can_manage && <>
        <h3>Manage subscription</h3>
        <form key={view.subscription.revision} className="cc-filters" onSubmit={subscription}>
          <label>Plan<select name="plan" defaultValue={view.subscription.plan ?? 'starter'}>
            {view.plans.map(plan => <option key={plan} value={plan}>{title(plan)}</option>)}</select></label>
          <label>Subscription state<select name="state" defaultValue={view.subscription.plan ? view.subscription.configured_state : 'trial'}>
            {['trial', 'active', 'expired', 'suspended'].map(state => <option key={state} value={state}>{title(state)}</option>)}</select></label>
          <label>UTC access end date<input type="date" name="valid_until" defaultValue={view.subscription.valid_until ?? ''} /></label>
          <button type="submit" className="button" disabled={busy}>Save subscription</button>
        </form>
        <h3>Record manual billing</h3>
        <form className="cc-filters" onSubmit={bill}>
          <label>Reference<input name="reference" maxLength={120} required /></label>
          <label>Amount<input name="amount" inputMode="decimal" type="number" min="0" step="0.001" required /></label>
          <label>Currency code<CurrencySelect name="currency" required /></label>
          <label>Period start<input name="period_start" type="date" required /></label>
          <label>Period end<input name="period_end" type="date" required /></label>
          <button type="submit" className="button" disabled={busy}>Record billing reference</button>
        </form>
      </>}
      {owner && <>
        <h3>Recent billing records</h3>
        <p>Payment status is entered by an operator. StockWise does not verify or collect payment.</p>
        {view.billing.length ? <ul className="workflow-timeline">{view.billing.map(row => <li key={row.id}>
          <strong>{row.reference}</strong> · {formatCurrency(Number(row.amount), row.currency)} · {row.period_start} to {row.period_end}
          {' · '}{row.payment_status === 'operator_confirmed' ? 'Operator confirmed' : 'Unconfirmed'}
          {view.can_manage && row.payment_status === 'unconfirmed' && (toConfirm === row.id
            ? <p><button type="button" className="button" disabled={busy} onClick={() => void mutate('/billing/' + row.id + '/confirm', 'PUT')}>Confirm recorded payment</button>
              {' '}<button type="button" className="button" disabled={busy} onClick={() => setToConfirm(null)}>Cancel</button></p>
            : <p><button type="button" className="button" disabled={busy} onClick={() => setToConfirm(row.id)}>Review payment confirmation</button></p>)}
        </li>)}</ul> : <p>No manual billing records.</p>}
      </>}
    </>}
  </section>
}
