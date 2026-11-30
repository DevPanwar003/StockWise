import { createHash } from 'node:crypto'
import { pathToFileURL } from 'node:url'
import { setTimeout as delay } from 'node:timers/promises'

export const demoFile = 'stockwise-synthetic-demo.csv'
export const demoSeries = [
  ['Coffee-01', 'North'], ['Coffee-01', 'South'], ['Oats-02', 'North'],
]
export function demoCsv() {
  const rows = ['date,sku,store,units_sold,inventory,price,promotion,discount,category']
  const products = [['Coffee-01', 'Beverages', 8], ['Oats-02', 'Pantry', 5], ['Trail-03', 'Snacks', 4]]
  for (let day = 0; day < 180; day++) {
    const date = new Date(Date.UTC(2025, 0, day + 1)).toISOString().slice(0, 10)
    for (const [p, [product, category, price]] of products.entries()) {
      for (const [s, store] of ['North', 'South'].entries()) {
        const promo = (day + p * 3 + s) % 19 < 3
        const units = Math.max(0, 21 - 4 * p - 3 * s + Math.floor(day / 34) + [1, 0, 0, 1, 3, 6, 4][day % 7]
          + (promo ? 6 : 0) + ((day * 17 + p * 5 + s * 7) % 9) - 4)
        const inventory = p === 0 && s === 0 ? 35 + (179 - day) % 13 : 190 + p * 105 + s * 75
        rows.push([date, product, store, units, inventory, promo ? price * .9 : price, promo ? 1 : 0, promo ? .1 : 0, category].join(','))
      }
    }
  }
  return rows.join('\n') + '\n'
}

export async function seedDemo(address) {
  const base = new URL(address)
  if (!['127.0.0.1', 'localhost', '[::1]'].includes(base.hostname) || !['http:', 'https:'].includes(base.protocol)) {
    throw new Error('Seed a local StockWise workspace through a loopback URL.')
  }
  async function api(path, data, headers) {
    const response = await fetch(new URL(path, base), {
      redirect: 'error', signal: AbortSignal.timeout(30000), method: data === undefined ? 'GET' : 'POST',
      body: data === undefined ? undefined : headers ? data : JSON.stringify(data),
      headers: headers ?? { 'Content-Type': 'application/json' },
    })
    const body = await response.json()
    if (!response.ok) throw new Error(`${path} returned ${response.status}: ${typeof body.detail === 'string' ? body.detail : 'request failed'}`)
    return body
  }
  if ((await api('/api/capabilities')).read_only) throw new Error('Seed a dedicated writable workspace before enabling read-only mode.')
  const csv = demoCsv()
  const checksum = createHash('sha256').update(csv).digest('hex')
  const catalog = await api('/api/datasets?limit=100')
  if (catalog.next_offset !== null || catalog.versions.some(item => item.filename !== demoFile || item.sha256 !== checksum)) {
    throw new Error('This workspace contains other datasets. Seed a separate workspace to preserve them.')
  }
  let active = catalog.active
  if (!active) {
    const draft = catalog.versions[0]
      ? await api(`/api/datasets/${catalog.versions[0].id}`)
      : await api('/api/datasets', csv, { 'Content-Type': 'text/csv', 'X-Filename': demoFile })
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
    if (!result.selected_model) await api(`/api/models/runs/${candidate.id}/selection`, { model: choice.model })
  }
  return active
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  if (process.argv[2] === '--csv') process.stdout.write(demoCsv())
  else {
    const result = await seedDemo(process.argv[2] ?? 'http://127.0.0.1:8080')
    process.stdout.write(`Synthetic dataset v${result.version} is active with trained demo series.\n`)
  }
}

