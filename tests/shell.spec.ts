import { expect, test } from '@playwright/test'
import { routes } from '../src/routes'

test.use({ baseURL: async ({}, use) => { await use(process.env.STOCKWISE_TEST_URL) } })

test('every page loads through the sidebar and as a direct URL without browser errors', async ({ page }) => {
  test.setTimeout(90_000)
  await page.setViewportSize({ width: 1440, height: 900 })
  const workspaces: Record<string, string> = {
    '/operations': 'History filters',
    '/decisions': 'New proposal',
    '/alerts': 'Alert inbox',
    '/command-center': 'Automated monitoring',
    '/reports': 'Report schedule',
  }
  const errors: string[] = []
  page.on('pageerror', error => errors.push(error.message))
  page.on('console', message => { if (message.type() === 'error') errors.push(message.text()) })
  await page.goto('/')
  const sidebar = page.getByRole('navigation', { name: 'Main navigation' })
  for (const route of routes) {
    const link = sidebar.getByRole('link', { name: route.name, exact: true })
    await link.click()
    await expect(page.getByRole('heading', { level: 1, name: route.name, exact: true })).toBeVisible()
    await expect(link).toHaveAttribute('aria-current', 'page')
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(1440)
    await page.reload()
    await expect(page.getByRole('heading', { level: 1, name: route.name, exact: true })).toBeVisible()
    if (workspaces[route.path]) {
      await expect(page.getByRole('region', { name: workspaces[route.path], exact: true })).toBeVisible()
    } else if (route.path !== '/') {
      await expect(page.getByText(route.description)).toBeVisible()
    }
  }
  await page.goto('/missing')
  await expect(page.getByRole('heading', { name: 'Page not found' })).toBeVisible()
  await page.getByRole('link', { name: 'Back to Overview' }).click()
  await expect(page.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible()
  expect(errors).toEqual([])
})

test('theme persists, sidebar collapses, and page search handles matches and empty results', async ({ page }) => {
  await page.goto('/')
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  await page.getByRole('button', { name: 'Switch to light theme' }).click()
  await page.reload()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
  await page.getByRole('button', { name: 'Switch to dark theme' }).click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  const navigation = page.getByRole('navigation', { name: 'Main navigation' })
  const intelligence = navigation.getByRole('button', { name: 'Intelligence', exact: true })
  await intelligence.click()
  await expect(intelligence).toHaveAttribute('aria-expanded', 'false')
  await expect(navigation.getByRole('link', { name: 'Settings', exact: true })).toBeHidden()
  await intelligence.press('Enter')
  await expect(intelligence).toHaveAttribute('aria-expanded', 'true')
  await expect(navigation.getByRole('link', { name: 'Settings', exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Collapse sidebar' }).click()
  await expect(page.getByRole('button', { name: 'Expand sidebar' })).toBeVisible()
  await page.keyboard.press('Control+k')
  const search = page.getByRole('textbox', { name: 'Find a page' })
  await expect(search).toBeFocused()
  await search.fill('nothing here')
  await expect(page.getByRole('status')).toHaveText('No matching pages.')
  await search.fill('planner')
  await page.getByRole('dialog').getByRole('link', { name: 'Scenario Planner' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.getByRole('heading', { name: 'Scenario Planner' })).toBeVisible()
})

test('the sales period updates sample figures and the chart supports keyboard tooltips', async ({ page }) => {
  await page.route('**/api/analytics/demand', route => route.fulfill({ json: { dataset: null, report: null } }))
  await page.goto('/')
  await expect(page.getByText('Demo dataset', { exact: true })).toBeVisible()
  await expect(page.getByText('$128,450', { exact: true })).toBeVisible()
  await page.getByLabel('Sales period').selectOption('7 days')
  await expect(page.getByText('$31,860', { exact: true })).toBeVisible()
  await expect(page.getByText('Jun 24–30, 2025')).toBeVisible()
  const chart = page.locator('.recharts-surface[tabindex="0"]')
  await chart.focus()
  await chart.press('ArrowRight')
  await expect(page.locator('.recharts-tooltip-wrapper')).toBeVisible()
  await page.getByRole('link', { name: 'Open Forecast Studio' }).click()
  await expect(page.getByRole('heading', { name: 'Forecast Studio' })).toBeVisible()
})

for (const width of [320, 390, 768]) {
  test(`mobile navigation and layout at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 })
    await page.goto('/')
    await expect(page.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
    await page.getByRole('button', { name: 'Open navigation' }).click()
    const drawer = page.getByRole('dialog', { name: 'Workspace navigation' })
    await expect(drawer).toBeVisible()
    await drawer.getByRole('link', { name: 'Report Center', exact: true }).click()
    await expect(drawer).toHaveCount(0)
    await expect(page.getByRole('heading', { name: 'Report Center', exact: true })).toBeVisible()
    await expect(page.getByRole('region', { name: 'Report schedule' })).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
    await expect(page.getByRole('button', { name: 'Open navigation' })).toBeFocused()
  })
}
