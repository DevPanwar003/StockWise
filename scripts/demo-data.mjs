import { createHash } from 'node:crypto'
import { pathToFileURL } from 'node:url'
import { seedOperations } from './demo-operations.mjs'
import { setTimeout as delay } from 'node:timers/promises'

export const demoFile = 'stockwise-synthetic-workflows.csv'
const DAY = 86_400_000
const startDay = () => new Date(Date.now() - 180 * DAY).toISOString().slice(0, 10)
export const demoSeries = ['Coffee-01', 'Oats-02', 'Trail-03'].flatMap(product =>
  ['North', 'South'].map(store => [product, store]))
export function demoCsv(start = startDay(), currency = 'USD') {
  const rows = ['date,sku,store,units_sold,inventory,price,promotion,discount,category']
  const products = currency === 'INR' ? [['Coffee-01', 'Beverages', 149], ['Oats-02', 'Pantry', 95], ['Trail-03', 'Snacks', 79]] : [['Coffee-01', 'Beverages', 8], ['Oats-02', 'Pantry', 5], ['Trail-03', 'Snacks', 4]]
  for (let day = 0; day < 180; day++) {
    const date = new Date(new Date(start + 'T00:00:00Z').valueOf() + day * DAY).toISOString().slice(0, 10)
    for (const [p, [product, category, price]] of products.entries()) {
      for (const [s, store] of ['North', 'South'].entries()) {
        const promo = (day + p * 3 + s) % 19 < 3
        const units = Math.max(0, 21 - 4 * p - 3 * s + Math.floor(day / 34) + [1, 0, 0, 1, 3, 6, 4][day % 7]
          + (p === 0 && s === 0 && day >= 152 ? 22 : 0) + (promo ? 6 : 0) + ((day * 17 + p * 5 + s * 7) % 9) - 4)
        const inventory = p === 0 && s === 0 ? 35 + (179 - day) % 13 : 190 + p * 105 + s * 75
        rows.push([date, product, store, units, inventory, promo ? price * .9 : price, promo ? 1 : 0, promo ? .1 : 0, category].join(','))
      }
    }
  }
  return rows.join('\n') + '\n'
}

export async function seedDemo(address, { currency = 'USD' } = {}) {
  if (currency !== 'USD' && currency !== 'INR') throw new Error('Use the USD or INR synthetic fixture.')
  const filename = currency === 'INR' ? 'stockwise-synthetic-india.csv' : demoFile
  const base = new URL(address)
  if (!['127.0.0.1', 'localhost', '[::1]'].includes(base.hostname) || !['http:', 'https:'].includes(base.protocol)) {
    throw new Error('Seed a local StockWise workspace through a loopback URL.')
  }
  async function api(path, data, headers, method = data === undefined ? 'GET' : 'POST') {
    const response = await fetch(new URL(path, base), {
      redirect: 'error', signal: AbortSignal.timeout(30000), method,
      body: data === undefined ? undefined : headers ? data : JSON.stringify(data),
      headers: headers ?? { 'Content-Type': 'application/json' },
    })
    const body = await response.json()
    if (!response.ok) throw new Error(`${path} returned ${response.status}: ${typeof body.detail === 'string' ? body.detail : 'request failed'}`)
    return body
  }
  if ((await api('/api/capabilities')).read_only) throw new Error('Seed a dedicated writable workspace before enabling read-only mode.')
  if (!(await api('/api/auth/session')).demo) throw new Error('Use a disposable StockWise preview in synthetic demo mode.')
  const catalog = await api('/api/datasets?limit=100')
  if (catalog.next_offset !== null || catalog.versions.length > 1 || catalog.versions.some(item => item.filename !== filename)) {
    throw new Error('Use a fresh synthetic workspace to preserve existing datasets.')
  }
  const entry = catalog.versions[0]
  const prior = entry ? await api('/api/datasets/' + entry.id) : null
  const first = prior?.preview.rows[0].values[0] ?? startDay()
  if (!/^\d{4}-\d{2}-\d{2}$/.test(first)) throw new Error('The existing synthetic dataset has no valid anchor date.')
  const csv = demoCsv(first, currency)
  const checksum = createHash('sha256').update(csv).digest('hex')
  if (catalog.next_offset !== null || catalog.versions.some(item => item.filename !== filename || item.sha256 !== checksum)) {
    throw new Error('This workspace contains other datasets. Seed a separate workspace to preserve them.')
  }
  let active = catalog.active
  if (!active) {
    const draft = catalog.versions[0]
      ? prior
      : await api('/api/datasets', csv, { 'Content-Type': 'text/csv', 'X-Filename': filename })
    const validated = draft.report_id ? draft : await api(`/api/datasets/${draft.id}/validate`, { mapping: draft.preview.suggested_mapping })
    active = await api(`/api/datasets/${draft.id}/activate`, { report_id: validated.report_id, acknowledge_issues: true })
  }
  for (const [product, store] of demoSeries) {
    const catalog = await api('/api/models/runs')
    let candidate = catalog.runs.find(item => item.product === product && item.store === store && item.status !== 'failed')
    if (!candidate) candidate = await api('/api/models/runs', { version: active.version, product, store, seed: 42 })
    const deadline = Date.now() + 120000
    let result
    while (Date.now() < deadline) {
      result = await api(`/api/models/runs/${candidate.id}`)
      if (result.status !== 'running') break
      await delay(800)
    }
    if (result?.status !== 'completed') throw new Error(`Training did not complete for ${product} at ${store}.`)
    const choice = result.result.models.find(item => item.model === result.result.recommended && item.artifact_version)
      ?? result.result.models.find(item => item.model === 'seasonal_naive' && item.artifact_version)
    if (!choice) throw new Error(`No demo artifact for ${product} at ${store}.`)
    const model = result.selected_model ?? choice.model
    if (!result.selected_model) await api(`/api/models/runs/${candidate.id}/selection`, { model })
    await api('/api/forecasts/save', { version: active.version, product, store, run_id: result.id, model, horizon: 30 })
  }
  const fixture = await seedOperations(api, active.version, demoSeries, new Date().toISOString().slice(0, 10), currency)
  const sales = csv.trim().split('\n').slice(1).map(row => row.split(','))
  const expectedRevenue = sales.reduce((total, row) => total + Number(row[3]) * Math.round(Number(row[5]) * 100), 0) / 100
  const dashboard = await api('/api/command-center', {
    start: sales[0][0], end: sales.at(-1)[0], currency, confirmed_sales_currency: true,
  })
  if (dashboard.currency !== currency || dashboard.metrics.recorded_revenue.value === null || Math.abs(dashboard.metrics.recorded_revenue.value - expectedRevenue) > .005 ||
      dashboard.rows.length !== 6 || dashboard.rows.some(row => !row.forecast_ready || row.stock_source !== 'simulated') ||
      dashboard.purchasing.orders !== 1 || dashboard.pending_decisions < 1 || !(await api('/api/alerts')).rows.length) {
    throw new Error('Synthetic Command Center metrics did not match the seeded application evidence.')
  }
  if (currency === 'INR') {
    const [product, store] = demoSeries[0]
    const scope = { version: active.version, selection: { kind: 'pair', product, store },
      lead_days: 4, review_days: 7, service_level: .95 }
    const risk = await api('/api/inventory-risk', { version: active.version, scope: product })
    const plan = await api('/api/replenishment', { ...scope, items: [{ product, store, safety_stock: 0 }] })
    if (!risk.rows?.some(row => row.product === product && row.store === store && row.stock?.units != null) ||
        !plan.rows?.some(row => row.product === product && row.store === store && row.lead_time_demand != null) || !plan.summary) {
      throw new Error('The synthetic pilot did not produce an exact-scope stock assessment and purchase plan.')
    }
  }
  return { ...active, coverage: { currency, series: dashboard.rows.length, revenue: expectedRevenue,
    openOrders: dashboard.purchasing.orders, pendingDecisions: dashboard.pending_decisions, ...fixture } }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  if (process.argv[2] === '--csv') process.stdout.write(demoCsv())
  else {
    const result = await seedDemo(process.argv[2] ?? 'http://127.0.0.1:8080', { currency: process.argv.includes('--india') ? 'INR' : 'USD' })
    process.stdout.write(`Synthetic dataset v${result.version} is active with six saved forecasts and verified operational records.\n`)
  }
}
