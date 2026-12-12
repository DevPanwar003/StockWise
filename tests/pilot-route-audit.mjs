import assert from 'node:assert/strict'
import { chromium } from 'playwright'
import { routes } from '../src/routes.ts'
import { demoSeries, seedDemo } from '../scripts/demo-data.mjs'
import startPreview from './start-preview.ts'

const stop = await startPreview()
try {
  const url = process.env.STOCKWISE_TEST_URL
  const currency = process.env.STOCKWISE_AUDIT_CURRENCY ?? 'USD'
  const seeded = await seedDemo(url, { currency })
  async function api(path) {
    const response = await fetch(url + path)
    assert.equal(response.status, 200, path)
    return response.json()
  }
  for (const [product, store] of demoSeries) {
    const terms = await api('/api/suppliers/terms?' + new URLSearchParams({ version: seeded.version, product, store }))
    assert.equal(terms.rows[0]?.currency, currency)
  }
  const orders = (await api('/api/purchase-orders')).rows
  const reconciled = orders.find(order => order.status === 'received')
  assert.ok(reconciled)
  const invoices = await api('/api/purchase-orders/' + reconciled.id + '/invoices')
  assert.ok(invoices.rows.some(invoice => invoice.currency === currency && invoice.status === 'posted' && invoice.matching_status === 'matched'))
  assert.ok(invoices.billable.every(line => line.billable_quantity === 0))
  console.log('Independent ' + currency + ' workflow:', JSON.stringify(seeded.coverage))

  const browser = await chromium.launch({ channel: 'chrome' })
  const problems = []
  let audited = 0
  try {
    for (const width of [1440, 390]) {
      const context = await browser.newContext({ viewport: { width, height: 900 } })
      try {
        const page = await context.newPage()
        let location = '/'
        let theme = 'dark'
        page.on('pageerror', error => problems.push({ width, theme, location, problem: error.message }))
        page.on('response', response => {
          if (response.status() >= 400 && new URL(response.url()).pathname.startsWith('/api/')) {
            problems.push({ width, theme, location, problem: 'HTTP ' + response.status() + ' ' + new URL(response.url()).pathname })
          }
        })
        await page.goto(url)
        await page.getByRole('heading', { level: 1, name: 'Overview', exact: true }).waitFor()
        await page.getByText('Active dataset v' + seeded.version).waitFor()
        assert.equal(await page.getByText('$128,450', { exact: true }).count(), 0)
        const expectedUnits = '22,978'
        assert.equal(await page.getByText(expectedUnits, { exact: true }).count(), 1)
        await page.goto(url + '/command-center')
        const currencyField = page.getByLabel('Reporting currency')
        assert.equal(await currencyField.locator('option[value="IND"]').count(), 0)
        await currencyField.selectOption(currency)
        const confirmed = page.getByLabel('Source sales use this currency')
        await confirmed.check()
        await currencyField.selectOption(currency === 'INR' ? 'USD' : 'INR')
        assert.equal(await confirmed.isChecked(), false)
        for (theme of ['dark', 'light']) {
          if (theme === 'light') await page.getByRole('button', { name: 'Switch to light theme' }).click()
          for (const route of routes) {
            location = route.path
            await page.goto(url + route.path)
            await page.getByRole('heading', { level: 1, name: route.name, exact: true }).waitFor()
            await page.getByRole('status').filter({ hasText: /^(Loading|Checking .*…)/ }).first().waitFor({ state: 'hidden' }).catch(error => {
              throw new Error(route.path + ' did not finish loading at ' + width + 'px in ' + theme + ' theme', { cause: error })
            })
            const layout = await page.evaluate(async () => {
              await document.fonts.ready
              return { scroll: document.documentElement.scrollWidth, theme: document.documentElement.dataset.theme }
            })
            assert.equal(layout.theme, theme, route.path)
            if (layout.scroll > width) problems.push({ width, theme, location, problem: 'Overflow to ' + layout.scroll })
            audited += 1
          }
        }
      } finally { await context.close() }
    }
  } finally { await browser.close() }
  console.log('Chrome route checks: ' + audited)
  assert.deepEqual(problems, [])
} finally { await stop() }
