// Run from the repository root with Node 24 and a production build:
// node --experimental-strip-types scripts/retail-reliability.mjs [retail|bakery|supermarket]
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { setTimeout as sleep } from 'node:timers/promises'
import { chromium } from 'playwright'
import startPreview from '../tests/start-preview.ts'

const specifications = {
  retail: { products: 30, stores: 1, days: 365 },
  bakery: { products: 50, stores: 1, days: 180 },
  supermarket: { products: 200, stores: 3, days: 365 },
}
const day = 86400000
const dateAt = (date, offset) => new Date(Date.parse(date) + offset * day).toISOString().slice(0, 10)
const today = new Date().toISOString().slice(0, 10)
const currency = 'INR'
const product = 'P001'
const store = 'S01'

function fixture(spec, name) {
  const first = dateAt(today, -spec.days)
  const rows = ['day,sku,store,qty,price,promo,stock,category']
  const reference = { records: 0, units: 0, paise: 0, gaps: 0, duplicates: 0, lastPaise: 0 }
  const sampled = new Map()
  for (let d = 0; d < spec.days; d++) {
    const date = dateAt(first, d)
    for (let p = 0; p < spec.products; p++) {
      for (let s = 0; s < spec.stores; s++) {
        if (p >= 3 && (d * 11 + p * 13 + s * 17) % 127 === 0) {
          reference.gaps++
          continue
        }
        const sku = 'P' + String(p + 1).padStart(3, '0')
        const location = 'S' + String(s + 1).padStart(2, '0')
        const promotion = (d + p * 2 + s) % 31 < 3
        const intermittent = name === 'bakery' && p % 3 !== 1 && (d * 7 + p * 3) % 19 > 5
        const stock = p === 0 && s === 1 ? 1000 : p % 11 === 7 ? 0 : p % 13 === 5 ? 500 : 20 + p % 19
        const units = stock === 0 || intermittent ? 0 : 4 + p % 23 + s + [0, 2, 1, 0, 4, 8, 6][d % 7]
          + (d * 17 + p * 31 + s) % 5 + (promotion ? 5 : 0) + (d >= spec.days - 36 && p % 5 === 0 ? 8 : 0)
        const paise = (4500 + p * 125) * (promotion ? 8 : 10) / 10
        const line = [date, sku, location, units, (paise / 100).toFixed(2), promotion ? 'yes' : 'no', stock, 'C' + p % 9].join(',')
        if (p === 0 && s === 0) sampled.set(date, units)
        const duplicate = p >= 3 && (d * 37 + p * 47 + s) % 4019 === 0
        if (duplicate) {
          rows.push(line)
          reference.duplicates++
        }
        rows.push(line)
        reference.records += duplicate ? 2 : 1
        reference.units += units * (duplicate ? 2 : 1)
        reference.paise += units * paise * (duplicate ? 2 : 1)
        if (d === spec.days - 1 && p === 0 && s === 0) reference.lastPaise += units * paise
      }
    }
  }
  return { csv: rows.join('\n') + '\n', first, end: dateAt(today, -1), reference, sampled }
}

async function run(name, spec) {
  const stop = await startPreview()
  const url = process.env.STOCKWISE_TEST_URL
  let browser
  const evidence = { dataset: name, ...spec, seconds: {}, checks: {} }
  async function request(path, body, options = {}) {
    const headers = options.raw ? { 'Content-Type': 'text/csv', 'X-Filename': `test-${name}.csv` }
      : { 'Content-Type': 'application/json' }
    const response = await fetch(url + path, { headers, method: options.method ?? (body === undefined ? 'GET' : 'POST'),
      body: body === undefined ? undefined : options.raw ? body : JSON.stringify(body), signal: AbortSignal.timeout(180000) })
    const payload = options.text ? await response.text() : await response.json()
    assert.equal(response.ok, options.reject !== true, `${path} returned ${response.status}: ${JSON.stringify(payload.detail ?? '')}`)
    return payload
  }
  async function stage(label, callback) {
    const start = performance.now()
    try {
      const result = await callback()
      evidence.checks[label] = 'PASS'
      return result
    } catch (error) {
      evidence.checks[label] = { failure: error.message }
      return undefined
    } finally {
      evidence.seconds[label] = +((performance.now() - start) / 1000).toFixed(3)
    }
  }
  async function poll(callback) {
    const limit = performance.now() + 150000
    do {
      const result = await callback()
      if (result) return result
      await sleep(250)
    } while (performance.now() < limit)
    throw Error('Background operation did not finish within 150 seconds.')
  }
  const transition = (revision) => ({ request_id: randomUUID(), expected_revision: revision })
  try {
    const { csv, first, end, reference, sampled } = fixture(spec, name)
    evidence.reference = { ...reference, bytes: Buffer.byteLength(csv), first, end }
    const version = await stage('import', async () => {
      assert.equal((await request('/api/auth/session')).demo, true)
      assert.equal((await request('/api/datasets')).active, null)
      const draft = await request('/api/datasets', csv, { raw: true })
      const endpoint = '/api/datasets/' + draft.id
      const checked = await request(endpoint + '/validate', { mapping: draft.preview.suggested_mapping })
      assert.equal(checked.report.row_count, reference.records)
      assert.equal(checked.report.duplicates, reference.duplicates)
      assert.equal(checked.report.products, spec.products)
      assert.equal(checked.report.stores, spec.stores)
      await request(endpoint + '/activate', { report_id: checked.report_id, acknowledge_issues: false }, { reject: true })
      return (await request(endpoint + '/activate', { report_id: checked.report_id, acknowledge_issues: true })).version
    })
    if (!version) return evidence
    const scope = { version, product, store }
    await stage('analytics', async () => {
      const { report } = await request('/api/analytics/demand', { start: first, end, grain: 'month' })
      assert.equal(report.summary.records, reference.records)
      assert.equal(report.summary.units, reference.units)
      assert.equal(Math.round(report.summary.revenue * 100), reference.paise)
      const coverage = (await request('/api/command-center', {})).sales_coverage
      assert.deepEqual(coverage, { start: first, end, records: reference.records, observed_days: spec.days })
    })

    const trained = new Map()
    for (const location of spec.stores === 1 ? [store] : [store, 'S02']) {
      const key = { ...scope, store: location }
      const run = await stage('train-' + location, async () => {
        const queued = await request('/api/models/runs', { ...key, seed: 4205, backtest_horizon: 7 })
        const result = await poll(async () => {
          const item = await request('/api/models/runs/' + queued.id)
          return item.status !== 'running' && item
        })
        assert.equal(result.status, 'completed')
        return result
      })
      if (!run) continue
      if (location === store) await stage('backtest', async () => {
        const backtest = run.result.backtest
        const { validation, test } = backtest.windows
        assert.ok(validation.length && test.length)
        assert.ok(validation.at(-1).end < test[0].start)
        for (const windows of [validation, test]) {
          windows.forEach((window, i) => {
            assert.equal(dateAt(window.origin, 1), window.start)
            assert.equal(dateAt(window.origin, 7), window.end)
            if (i) assert.ok(windows[i - 1].end < window.start)
          })
        }
        const independent = key => {
          const pairs = test.flatMap(window => Array.from({ length: 7 }, (_, i) => [
            sampled.get(dateAt(window.origin, i + 1)), sampled.get(dateAt(window.origin, key === 'naive' ? 0 : i - 6)),
          ]))
          const errors = pairs.map(([a, p]) => p - a)
          const sum = xs => xs.reduce((a, b) => a + b, 0)
          return { mae: sum(errors.map(Math.abs)) / errors.length,
            rmse: Math.sqrt(sum(errors.map(e => e * e)) / errors.length),
            wape: sum(errors.map(Math.abs)) / sum(pairs.map(([a]) => a)), bias: sum(errors) / errors.length }
        }
        const model = backtest.auto.model
        const models = Object.fromEntries(backtest.models.filter(item => ['naive', 'seasonal_naive', model].includes(item.model))
          .map(item => [item.model, item.test]))
        for (const baseline of ['naive', 'seasonal_naive']) {
          for (const [metric, expected] of Object.entries(independent(baseline))) {
            assert.ok(Math.abs(models[baseline][metric] - expected) < 1e-9, baseline + ': ' + metric)
          }
        }
        evidence.forecast = { selected: model, selection: backtest.auto.status, validation, test, models }
      })
      await stage('forecast-' + location, async () => {
        const model = run.result.backtest.auto.model ?? 'seasonal_naive'
        const inputs = { ...key, run_id: run.id, model, horizon: 30 }
        const forecast = await request('/api/forecasts', inputs)
        assert.equal(forecast.points.length, 30)
        assert.equal(forecast.points[0].date, today)
        assert.ok(forecast.points.every(point => Number.isFinite(point.forecast) && point.forecast >= 0))
        await request('/api/forecasts', { ...inputs, product: 'P002' }, { reject: true })
        await request('/api/forecasts/save', inputs)
        trained.set(location, forecast)
      })
    }

    const terms = await stage('supplier-setup', async () => {
      await request('/api/suppliers/mappings', { ...scope, stock_code: 'TEST-001', create_stock_item: true })
      if (spec.stores > 1) await request('/api/suppliers/mappings', {
        ...scope, store: 'S02', stock_code: 'TEST-002', create_stock_item: true,
      })
      const result = []
      for (const i of [0, 1]) {
        const supplier = await request('/api/suppliers', { code: 'TEST-' + i, name: 'Fixture Supplier ' + i })
        const term = await request(`/api/suppliers/${supplier.id}/items`, { stock_code: 'TEST-001', supplier_sku: '001',
          unit: 'each', currency, unit_cost: i === 0 ? '25.00' : '20.00',
          pack_size: 5, minimum_order: 10, max_order: 40, lead_days: i === 0 ? 2 : 5 })
        result.push({ supplier, term })
      }
      return result
    })
    const snapshotSelection = snapshot => request('/api/inventory-snapshots/selection', {
      version, snapshot_id: snapshot.id, expected_snapshot_id: snapshot.previous ?? null, confirmed: true,
    })
    await stage('stock-evidence', async () => {
      const simulated = await request('/api/inventory-snapshots', { version, source: 'simulated' })
      await snapshotSelection(simulated)
      assert.ok(terms?.length)
      const { term } = terms[0]
      const body = { ...scope, horizon: 7, currency, budget: '350.00', quotes: [
        { term_id: term.id, quote_revision: term.quote_revision, verified_on: today, capacity: 20 },
      ] }
      const refused = await request('/api/multi-supplier', body)
      assert.equal(refused.status, 'unavailable')
      assert.match(refused.reason, /simulat/i)
      const observedFixture = await request('/api/inventory-snapshots', { version, source: 'manual', snapshot_date: end,
        rows: [{ product, store, units: 0 }, ...(spec.stores > 1 ? [{ product, store: 'S02', units: 1000 }] : [])] })
      await snapshotSelection({ ...observedFixture, previous: simulated.id })
      const risk = await request('/api/inventory-risk', { version, scope: product, lead_days: 4 })
      assert.equal(risk.rows.find(row => row.store === store).stock.units, 0)
      assert.equal(risk.rows.find(row => row.store === store).stock.source_kind, 'manual')
      assert.ok(trained.has(store))
    })
    await stage('replenishment', async () => {
      const inputs = { version, selection: { kind: 'pair', product, store },
        lead_days: 4, review_days: 7, service_level: .95, budget: '350.00',
        items: [{ product, store, unit_cost: '25.00', pack_size: 5, minimum_order: 10, max_order: 40, safety_stock: 0 }] }
      const plan = await request('/api/replenishment', inputs)
      const comparison = await request('/api/replenishment/budget-scenarios', { inputs, custom_budget: '600.00' })
      assert.equal(comparison.scenarios[0].purchase_cost_cents, plan.summary.known_cost_cents)
      assert.ok(comparison.scenarios.every(row => row.purchase_cost_cents === null || row.purchase_cost_cents <= row.budget_cents))
      assert.deepEqual(comparison.scenarios.slice(0, 4).map(row => row.budget_cents), [35000, 43750, 52500, 60000])
      evidence.budgetScenarios = comparison.scenarios
      const row = plan.rows[0]
      assert.equal(row.product, product)
      assert.equal(row.planned_units % 5, 0)
      assert.ok(row.planned_units >= 10 && row.planned_units <= 40)
      assert.equal(plan.summary.known_cost_cents, row.planned_units * 2500)
      assert.ok(plan.summary.known_cost_cents <= 35000)
      evidence.planned = { quantity: row.planned_units, costPaise: plan.summary.known_cost_cents, status: plan.summary.optimization }
    })
    if (terms) await stage('supplier-allocation', async () => {
      const body = { ...scope, horizon: 7, currency, budget: '350.00', quotes: terms.map(({ term }) =>
        ({ term_id: term.id, quote_revision: term.quote_revision, verified_on: today, capacity: 20 })) }
      const plan = await request('/api/multi-supplier', body)
      assert.ok(['optimal', 'feasible', 'feasible_timeout'].includes(plan.status), plan.reason ?? plan.status)
      assert.ok(plan.rows.length)
      assert.ok(Number(plan.remaining_budget) >= 0)
      assert.ok(plan.rows.every(row => row.quantity >= 10 && row.quantity % 5 === 0 && row.quantity <= 20))
      const wrongCurrency = await request('/api/multi-supplier', { ...body, currency: 'USD' })
      assert.ok(wrongCurrency.rows.length === 0)
      evidence.supplierAllocation = plan.rows.map(row => ({ quantity: row.quantity, cost: row.quoted_total }))
    })
    if (spec.stores > 1) await stage('transfer', async () => {
      const result = await request('/api/stock-transfers', { version, product, horizon: 7, currency,
        confirms_same_each: true, reserves: { S02: 20, S01: 0 },
        routes: [{ donor: 'S02', recipient: 'S01', transit_days: 2, capacity: 20, minimum: 1 }] })
      assert.ok(result.rows.length, JSON.stringify(result.sites))
      const [row] = result.rows
      assert.ok(row.quantity > 0 && row.quantity <= 20 && row.donor_minimum_balance >= 20)
      assert.equal(1000 - row.donor_after_dispatch, row.quantity)
      assert.equal(row.estimated_savings, null)
      evidence.transfer = row.quantity
    })
    else evidence.checks.transfer = 'N/A (single store)'

    if (terms) await stage('procurement', async () => {
      const [{ supplier, term }] = terms
      const order = await request('/api/purchase-orders', { request_id: randomUUID(), version, supplier_id: supplier.id,
        currency, order_number: 'FIXTURE-0001', lines: [{ term_id: term.id, quantity: 20, promised_date: today }] })
      const path = '/api/purchase-orders/' + order.id
      await request(path + '/transition', { ...transition(order.revision), action: 'issue' })
      const issue = await request(path)
      async function receive(quantity, reference) {
        const receipt = await request(path + '/receipts', { request_id: randomUUID(), delivery_reference: reference,
          actual_date: today, lines: [{ order_line_id: issue.lines[0].id, quantity }] })
        return request(path + '/receipts/' + receipt.id + '/post', transition(receipt.revision))
      }
      const partial = await receive(8, 'TEST-PARTIAL')
      const balance = await request(path)
      assert.equal(balance.status, 'partially_received')
      assert.equal(balance.lines[0].outstanding_quantity, 12)
      await receive(12, 'TEST-FINAL')
      assert.equal((await request(path)).status, 'received')
      const invoice = await request(path + '/invoices', { request_id: randomUUID(), invoice_number: 'FIXTURE-INV',
        invoice_date: today, currency, lines: [{ receipt_line_id: partial.lines[0].id, quantity: 8,
          unit_cost: '25.00', tax: '0', discount: '0' }] })
      assert.equal(invoice.matching_status, 'matched')
      const posted = await request(path + '/invoices/' + invoice.id + '/post', transition(invoice.revision))
      assert.equal(posted.status, 'posted')
      assert.equal(posted.totals.total, '200.00')
    })
    await stage('report', async () => {
      await request('/api/reports/schedules/weekly', { product, store, currency, confirmed_sales_currency: true }, { method: 'PUT' })
      const job = await request('/api/reports/schedules/weekly/run', {})
      const row = await poll(async () => (await request('/api/reports?cadence=weekly')).rows
        .find(item => item.id === job.id && (item.result?.report_id || item.status === 'failed')))
      assert.ok(row.result?.report_id)
      const path = '/api/reports/' + row.result.report_id
      const report = await request(path)
      assert.equal(new Date(report.period_start).getUTCDay(), 1)
      assert.equal(dateAt(report.period_start, 6), report.period_end)
      assert.ok(report.period_end < today)
      const expectedPaise = csv.trim().split('\n').slice(1).reduce((total, line) => {
        const [date, sku, location, quantity, price] = line.split(',')
        return sku === product && location === store && date >= report.period_start && date <= report.period_end
          ? total + Number(quantity) * Math.round(Number(price) * 100) : total
      }, 0)
      assert.equal(Math.round(report.metrics.find(metric => metric.metric === 'recorded_revenue').value * 100), expectedPaise)
      const exported = await request(path + '/csv', undefined, { text: true })
      assert.ok(exported.includes(`"Metrics","Recorded revenue",${expectedPaise / 100},"recorded"`))
      evidence.reportStatus = report.status
    })
    await stage('chrome', async () => {
      browser = await chromium.launch({ channel: 'chrome' })
      const page = await browser.newPage()
      const errors = []
      page.on('pageerror', error => errors.push(error.message))
      for (const [route, title] of [['/', 'Overview'], ['/data-center', 'Data Center'], ['/replenishment', 'Replenishment'], ['/reports', 'Report Center'], ['/command-center', 'Business Command Center']]) {
        for (const width of [1440, 390]) {
          await page.setViewportSize({ width, height: 900 })
          const response = await page.goto(url + route)
          assert.ok(response.ok())
          await page.getByRole('heading', { name: title, exact: true }).waitFor({ timeout: 30000 })
          if (route === '/') {
            await page.getByRole('heading', { name: 'What should I do today?' }).waitFor({ timeout: 30000 })
            await page.getByText('Checking current planning evidence…').waitFor({ state: 'hidden', timeout: 30000 })
            await page.getByText(/Narrow the scope in Command Center/).waitFor({ timeout: 10000 })
          }
          if (route === '/data-center') {
            const setup = page.getByRole('region', { name: 'First import checklist' })
            await setup.getByText('Download CSV templates and validation guide').click()
            for (const title of ['Sales', 'Products', 'Inventory', 'Suppliers']) {
              const link = setup.getByRole('link', { name: title + ' CSV template' })
              const download = page.waitForEvent('download')
              await link.click()
              assert.equal((await download).suggestedFilename(), title.toLowerCase() + '-template.csv')
            }
          }
          if (route === '/replenishment' && spec.stores === 1) {
            await page.getByLabel('Supplier lead days', { exact: true }).fill('4')
            await page.getByLabel('Review period (days)', { exact: true }).fill('7')
            await page.getByLabel('Budget (optional)', { exact: true }).fill('350')
            await page.getByRole('button', { name: 'Calculate purchase plan' }).click()
            const pager = page.getByRole('navigation', { name: 'Purchase plan pages' })
            await pager.getByRole('button', { name: 'Next rows' }).click()
            const table = page.getByRole('region', { name: 'Purchase plan data' })
            const second = await table.getByRole('rowheader').allTextContents()
            assert.equal(second.length, Math.min(20, spec.products - 20))
            await pager.getByRole('button', { name: 'Previous rows' }).click()
            const first = await table.getByRole('rowheader').allTextContents()
            assert.equal(new Set([...first, ...second]).size, first.length + second.length)
            const budget = page.getByRole('heading', { name: 'Planning budget', exact: true }).locator('..')
            assert.match(await budget.innerText(), /350\.00/)
            const comparisons = page.getByRole('region', { name: 'Budget and service scenarios' })
            await comparisons.getByLabel('Custom comparison budget (optional)').fill('600')
            await comparisons.getByRole('button', { name: 'Compare budgets' }).click()
            await comparisons.getByRole('rowheader', { name: 'Custom budget' }).waitFor()
            assert.match(await budget.innerText(), /350\.00/)

          }
          if (route === '/reports') {
            await page.getByRole('button', { name: 'View latest completed report' }).click()
            await page.getByRole('region', { name: 'Report at a glance' }).getByText(/Recorded revenue/).waitFor()
            if (width === 390) {
              await page.getByRole('button', { name: 'Scroll Business metrics table right' }).click()
              const scroll = page.getByRole('region', { name: 'Business metrics table' })
              await scroll.evaluate(node => new Promise(resolve => requestAnimationFrame(resolve)))
              assert.ok(await scroll.evaluate(node => node.scrollLeft) > 0)
            }
          }
          if (route === '/command-center') {
            await page.getByText(/series matched/).waitFor()
            await page.getByLabel('Exact product ID').fill(product)
            await page.getByLabel('Exact store ID').fill(store)
            await page.getByRole('button', { name: 'Apply filters' }).click()
            await page.getByText(/Choose and apply a reporting currency/).waitFor()
            await page.getByLabel('Reporting currency').selectOption(currency)
            await page.getByRole('button', { name: 'Apply filters' }).click()
            const pilot = page.getByRole('region', { name: 'Pilot value estimate' })
            for (const [label, value] of [['Additional sales fulfilled (units)', '100'], ['Contribution per additional unit', '20'],
              ['Average reduction in inventory value', '36500'], ['Annual holding cost (%)', '10'], ['Incremental pilot costs', '1000']]) {
              await pilot.getByLabel(label, { exact: true }).fill(value)
            }
            await pilot.getByRole('button', { name: 'Estimate 30-day value' }).click()
            await pilot.getByText('Estimated ROI: 130%', { exact: true }).waitFor()
            await pilot.getByLabel('Incremental pilot costs', { exact: true }).fill('0')
            await pilot.getByRole('button', { name: 'Estimate 30-day value' }).click()
            await pilot.getByText(/Unavailable with zero pilot costs/).waitFor()
            await page.getByText('No outstanding purchase commitments in this scope.').waitFor()
          }
          const size = await page.evaluate(() => document.documentElement.scrollWidth)
          if (size > width) errors.push(`${route} at ${width} px: document width ${size}`)
        }
      }
      assert.deepEqual(errors, [])
    })
  } finally {
    try { await browser?.close() } finally { await stop() }
  }
  return evidence
}

if (process.argv[2] === '--simulation-fixtures') {
  for (const [name, spec] of Object.entries(specifications)) {
    const { csv, reference } = fixture(spec, name)
    console.log(JSON.stringify({ name, spec, reference, csv }))
  }
} else {
  const selected = process.argv[2] ? { [process.argv[2]]: specifications[process.argv[2]] } : specifications
  for (const [name, spec] of Object.entries(selected)) {
    if (!spec) throw Error('Choose retail, bakery or supermarket.')
    const result = await run(name, spec)
    console.log(JSON.stringify(result))
    if (Object.values(result.checks).some(value => typeof value === 'object')) process.exitCode = 1
  }

}
