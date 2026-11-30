import { expect, test, type Page } from '@playwright/test'
import { writeFile } from 'node:fs/promises'
import { seedDemo } from './demo-data.mjs'

const records: Record<string, object> = {}
async function open(page: Page, route: string, heading: string, locatorText: string) {
  const start = performance.now()
  await page.goto(route)
  await expect(page.getByRole('heading', { level: 1, name: heading })).toBeVisible()
  await expect(page.getByText(locatorText, { exact: true }).first()).toBeVisible()
  const navigation = await page.evaluate(() => {
    const entry = performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming
    return { domContentLoadedMs: Math.round(entry.domContentLoadedEventEnd), transferredBytes: entry.transferSize }
  })
  records[route] = { ...navigation, evidenceVisibleMs: Math.round(performance.now() - start) }
}

async function series(page: Page) {
  await page.getByRole('button', { name: 'Store All stores' }).click()
  await page.getByRole('group', { name: 'Store options' }).getByRole('button', { name: 'North', exact: true }).click()
  await page.getByRole('button', { name: 'Product All products' }).click()
  await page.getByRole('group', { name: 'Product options' }).getByRole('button', { name: 'Coffee-01', exact: true }).click()
}

test.use({ baseURL: async ({}, use) => { await use(process.env.STOCKWISE_TEST_URL) } })
test('capture portfolio screenshots from an isolated synthetic dataset', async ({ page }) => {
  test.setTimeout(180000)
  await seedDemo(process.env.STOCKWISE_TEST_URL)
  await page.setViewportSize({ width: 1440, height: 960 })
  const capture = async (file: string) => {
    await page.evaluate(() => window.scrollTo(0, 0))
    await page.screenshot({ path: `docs/screenshots/${file}.png`, animations: 'disabled' })
  }
  await open(page, '/data-center', 'Data Center', 'stockwise-synthetic-demo.csv')
  await page.getByRole('button', { name: /Active version/ }).click()
  await expect(page.getByRole('heading', { name: 'Validation and quality report' })).toBeVisible()
  await capture('data-center')

  await open(page, '/demand-analytics', 'Demand Analytics', 'stockwise-synthetic-demo.csv')
  await expect(page.getByRole('heading', { name: 'Sales trend' })).toBeVisible()
  await capture('demand-analytics')

  await open(page, '/forecast-studio', 'Forecast Studio', 'stockwise-synthetic-demo.csv')
  await series(page)
  await page.getByRole('button', { name: 'Generate forecast' }).click()
  await expect(page.getByRole('heading', { name: 'Daily forecast' })).toBeVisible()
  await capture('forecast-studio')

  await open(page, '/inventory-risk', 'Inventory Risk', 'stockwise-synthetic-demo.csv')
  await expect(page.getByRole('heading', { name: 'Inventory risk table' })).toBeVisible()
  await capture('inventory-risk')

  await open(page, '/insights', 'Insights', 'stockwise-synthetic-demo.csv')
  await series(page)
  await expect(page.getByRole('heading', { name: 'Next-day prediction explained' })).toBeVisible()
  await page.getByRole('heading', { name: 'Next-day prediction explained' }).scrollIntoViewIfNeeded()
  await page.screenshot({ path: 'docs/screenshots/insights.png', animations: 'disabled' })

  await writeFile('.release-tools/browser-timing.json', JSON.stringify(records, null, 2) + '\n')
  console.log(JSON.stringify(records))
})

