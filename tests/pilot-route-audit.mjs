import assert from 'node:assert/strict'
import { chromium } from 'playwright'
import { routes } from '../src/routes.ts'
import { demoSeries, seedDemo } from '../scripts/demo-data.mjs'
import startPreview from './start-preview.ts'

const stop = await startPreview()
try {
  const url = process.env.STOCKWISE_TEST_URL
  const seeded = await seedDemo(url, { currency: 'USD' })
  async function api(path) {
    const response = await fetch(url + path)
    assert.equal(response.status, 200, path)
    return response.json()
  }
  for (const [product, store] of demoSeries) {
    const terms = await api('/api/suppliers/terms?' + new URLSearchParams({ version: seeded.version, product, store }))
    assert.equal(terms.rows[0]?.currency, 'USD')
  }
  const orders = (await api('/api/purchase-orders')).rows
  const reconciled = orders.find(order => order.status === 'received')
  assert.ok(reconciled)
  const invoices = await api('/api/purchase-orders/' + reconciled.id + '/invoices')
  assert.ok(invoices.rows.some(invoice => invoice.currency === 'USD' && invoice.status === 'posted' && invoice.matching_status === 'matched'))
  assert.ok(invoices.billable.every(line => line.billable_quantity === 0))
  console.log('Independent USD workflow:', JSON.stringify(seeded.coverage))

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
        for (theme of ['dark', 'light']) {
          if (theme === 'light') await page.getByRole('button', { name: 'Switch to light theme' }).click()
          for (const route of routes) {
            location = route.path
            await page.goto(url + route.path)
            await page.getByRole('heading', { level: 1, name: route.name, exact: true }).waitFor()
            await page.waitForLoadState('networkidle')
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
