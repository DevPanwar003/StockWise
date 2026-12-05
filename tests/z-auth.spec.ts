import { expect, test } from '@playwright/test'

test.use({ baseURL: async ({}, use) => { await use(process.env.STOCKWISE_TEST_URL) } })

test('the session gate preserves a deep link and hides it after sign-out', async ({ page }) => {
  let authenticated = false
  let allowSignIn = false
  const status = () => ({ authenticated, configured: true, demo: false, expires_at: null })
  await page.route('**/api/auth/**', async route => {
    const path = new URL(route.request().url()).pathname
    if (path.endsWith('/login')) {
      if (!allowSignIn) return route.fulfill({ status: 401 })
      authenticated = true
    }
    if (path.endsWith('/logout')) {
      authenticated = false
      return route.fulfill({ status: 204 })
    }
    return route.fulfill({ json: status() })
  })
  await page.goto('/settings')
  await expect(page.getByRole('heading', { name: 'StockWise Intelligence' })).toBeVisible()
  await expect(page.getByRole('navigation', { name: 'Breadcrumb' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await expect(page.getByRole('alert')).toContainText('workspace gateway')
  allowSignIn = true
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Settings', exact: true })).toBeVisible()
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Settings', exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Sign out' }).click()
  await expect(page.getByRole('button', { name: 'Sign in', exact: true })).toBeVisible()
  await expect(page.getByRole('navigation', { name: 'Breadcrumb' })).toHaveCount(0)
})

test('the real isolated preview is labelled synthetic', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByText('Isolated synthetic demo', { exact: true })).toBeVisible()
  const response = await page.request.get('/api/auth/session')
  expect(await response.json()).toMatchObject({ authenticated: true, demo: true })
})
