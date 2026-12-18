import { CurrencySelect } from './ui/CurrencySelect'
import { useState } from 'react'
import { Link } from 'react-router-dom'

const templates = [
  { title: 'Sales', filename: 'sales-template.csv', header: 'date,product_id,store_id,units_sold,price,category', example: '2026-01-01,SKU-001,STORE-01,4,125.00,Pantry' },
  { title: 'Products', filename: 'products-template.csv', header: 'stock_code,product_id,store_id,unit', example: 'STOCK-001,SKU-001,STORE-01,each' },
  { title: 'Inventory', filename: 'inventory-template.csv', header: 'product,store,units,inbound,arrival', example: 'SKU-001,STORE-01,32,10,2026-01-10' },
  { title: 'Suppliers', filename: 'suppliers-template.csv', header: 'supplier_code,supplier_name,stock_code,supplier_sku,unit,currency,unit_cost,pack_size,minimum_order,max_order,lead_days', example: 'VENDOR-001,Example Wholesale,STOCK-001,V-001,each,INR,80.00,5,5,100,4' },
]

const registrationExample = {
  name: 'Example India Retail', industry: 'Retail', currency: 'INR',
  timezone: 'Asia/Kolkata', locale: 'en-IN', region: 'IN', owner_issuer: '', owner_subject: '',
}

type Coverage = {
  status: 'sales_required' | 'scope_required' | 'assessed'
  limit: number; series: number; stores: string[]; storeless: number
  forecast_ready: number; stock_available: number; simulated_stock: number; forecast_and_stock: number
  supplier_terms: number; supplier_currencies: string[]
}

function downloadLink(content: string, type: string) {
  return 'data:' + type + ';charset=utf-8,' + encodeURIComponent(content)
}

const validation = [
  'Use YYYY-MM-DD dates and nonnegative units. Check duplicate rows and confirm the recorded currency before reporting revenue.',
  'Use exact product and store IDs from active sales. Give each stock item a stable code and use the same quantity unit throughout.',
  'Enter nonnegative quantities. Set the count date in the upload form. When including inbound units, provide the expected arrival date.',
  'Map the stock code first. Enter a currency code such as INR and a quote per unit. Review minimums, pack sizes and lead days before applying.',
]

export function ImportTemplates() {
  return <details>
    <summary>Download CSV templates and validation guide</summary>
    <p>Replace the example rows and keep the headers. Validate each file and review findings before activating or applying the import.</p>
    <ul>{templates.map((item, index) => <li key={item.filename}><a className="workflow-link" download={item.filename}
      href={downloadLink(item.header + '\n' + item.example + '\n', 'text/csv')}>{item.title} CSV template</a>
      <p>{validation[index]}</p></li>)}</ul>
  </details>
}

export function PilotGuide({ hasProfile, hasSales, canImport, canAdmin }: {
  hasProfile: boolean; hasSales: boolean; canImport: boolean; canAdmin: boolean
}) {
  const [registration, setRegistration] = useState<typeof registrationExample | null>(null)
  const [coverage, setCoverage] = useState<Coverage | null>(null)
  const [state, setState] = useState<'idle' | 'loading' | 'error'>('idle')

  async function assess(form: HTMLFormElement) {
    const values = new FormData(form)
    const params = new URLSearchParams()
    for (const field of ['product', 'store']) {
      const value = values.get(field)
      if (typeof value === 'string' && value) params.set(field, value)
    }
    setState('loading'); setCoverage(null)
    try {
      const response = await fetch('/api/onboarding/readiness?' + params)
      if (!response.ok) throw new Error()
      setCoverage(await response.json())
      setState('idle')
    } catch {
      setState('error')
    }
  }

  return <>
    <h3>Pilot setup checklist</h3>
    <ol className="workflow-timeline">
      <li>{hasProfile ? 'Review the registered business profile above.' : 'Ask the operator to register the business profile.'}
        {' '}Business currency is a preference. Confirm each import’s recorded currency before using revenue.</li>
      <li>Choose stable store IDs and use the exact same IDs, including leading zeroes, in sales, inventory and product mappings.
        A business with one unnamed location can leave Store ID unmapped.</li>
      <li>Review sales mapping, dates and duplicates before activation. Save inventory with a snapshot date and reconcile every unmatched row before activating it.</li>
      <li>Use the same quantity unit across sales, stock and supplier terms. Map each product and store to a stock item before adding a quote with an explicit currency.</li>
    </ol>
    {canAdmin && <details>
      <summary>Prepare an operator registration</summary>
      <p>Send the file to your operator for approval and provisioning. This form does not create or change a workspace.</p>
      <form className="cc-filters" onChange={() => setRegistration(null)} onSubmit={event => {
        event.preventDefault()
        const input = new FormData(event.currentTarget)
        setRegistration({
          name: String(input.get('name')).trim(), industry: String(input.get('industry')).trim(),
          currency: String(input.get('currency')), timezone: String(input.get('timezone')).trim(),
          locale: String(input.get('locale')).trim(), region: String(input.get('region')),
          owner_issuer: String(input.get('owner_issuer')), owner_subject: String(input.get('owner_subject')),
        })
      }}>
        <label>Business name<input name="name" required maxLength={120} defaultValue={registrationExample.name} /></label>
        <label>Industry<input name="industry" required maxLength={100} defaultValue={registrationExample.industry} /></label>
        <label>Business currency code<CurrencySelect name="currency" required defaultValue={registrationExample.currency} /></label>
        <label>IANA business timezone<input name="timezone" required maxLength={80} defaultValue={registrationExample.timezone} /></label>
        <label>Business locale<input name="locale" required maxLength={35} defaultValue={registrationExample.locale} /></label>
        <label>Country or region code<input name="region" required maxLength={2} pattern="[A-Z]{2}" defaultValue={registrationExample.region} /></label>
        <label>Verified owner issuer<input name="owner_issuer" required maxLength={255} /></label>
        <label>Verified owner subject<input name="owner_subject" required maxLength={255} /></label>
        <button type="submit" className="button">Prepare registration file</button>
      </form>
      {registration && <a className="workflow-link" download="business-registration.json"
        href={downloadLink(JSON.stringify(registration, null, 2) + '\n', 'application/json')}>Download operator registration</a>}
    </details>}
    {canImport && <ImportTemplates />}
    {canImport && <Link className="workflow-link" to="/data-center#business-imports">Open business imports</Link>}
    <h3>Data readiness</h3>
    {hasSales ? <form className="cc-filters" onSubmit={event => { event.preventDefault(); void assess(event.currentTarget) }}>
      <label>Exact product ID<input name="product" maxLength={120} /></label>
      <label>Exact store ID<input name="store" maxLength={120} /></label>
      <button type="submit" className="button" disabled={state === 'loading'}>Assess readiness</button>
    </form> : <p>Activate a validated sales version to assess forecast, stock and supplier coverage.</p>}
    {state === 'loading' && <p role="status">Checking current planning evidence…</p>}
    {state === 'error' && <p role="alert">Readiness is unavailable. Check the active dataset and try again.</p>}
    {coverage?.status === 'sales_required' && <p role="status">Activate sales before running the assessment.</p>}
    {coverage?.status === 'scope_required' && <p role="status">This scope contains {coverage.series} series. Start with one exact product and store. A store alone may still exceed {coverage.limit} series.</p>}
    {coverage?.status === 'assessed' && (coverage.series ? <>
      <dl className="settings-details">
        <div><dt>Stores in scope</dt><dd>{coverage.stores.join(', ') || 'None recorded'}{coverage.storeless ? ' · ' + coverage.storeless + ' storeless series' : ''}</dd></div>
        <div><dt>Usable 30-day forecasts</dt><dd>{coverage.forecast_ready} of {coverage.series}</dd></div>
        <div><dt>On-hand evidence</dt><dd>{coverage.stock_available} of {coverage.series} · {coverage.simulated_stock} simulated</dd></div>
        <div><dt>Forecast and stock together</dt><dd>{coverage.forecast_and_stock} of {coverage.series}</dd></div>
        <div><dt>Mapped quotes with cost and lead time</dt><dd>{coverage.supplier_terms} of {coverage.series}{coverage.supplier_currencies.length > 0 && ' · ' + coverage.supplier_currencies.join(', ')}</dd></div>
      </dl>
      <p>Coverage is a starting point. Check freshness, supplier compatibility and approvals before acting.</p>
      <Link className="workflow-link" to={coverage.forecast_ready ? "/forecast-studio" : "/model-lab"}>{coverage.forecast_ready ? "Review and save a forecast" : "Train the first model"}</Link>{' · '}
      <Link className="workflow-link" to="/inventory-risk">Review stock evidence</Link>{' · '}
      <Link className="workflow-link" to="/replenishment">Configure suppliers and review a plan</Link>{' · '}
      <Link className="workflow-link" to="/reports#report-schedule">Set up the weekly report</Link>
    </> : <p role="status">No series match those exact identifiers.</p>)}
  </>
}
