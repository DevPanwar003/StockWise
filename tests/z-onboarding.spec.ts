import { expect, test } from '@playwright/test'

test.use({ baseURL: async ({}, use) => { await use(process.env.STOCKWISE_TEST_URL) } })

test('owner sees setup progress, creates a private invitation and switches verified workspaces', async ({ page }) => {
  const workspaces = [{ id: 'first', name: 'North Retail' }, { id: 'second', name: 'South Retail' }]
  let selected = workspaces[0].id
  await page.route('**/api/auth/session', route => route.fulfill({ json: {
    authenticated: true, configured: true, demo: false, expires_at: null, role: 'owner',
    tenant_id: selected, workspaces, permissions: ['read', 'admin', 'data'],
  } }))
  await page.route('**/api/auth/switch', route => {
    selected = route.request().postDataJSON().tenant_id
    return route.fulfill({ json: { tenant_id: selected } })
  })
  await page.route('**/api/onboarding', route => route.fulfill({ json: {
    business: { name: workspaces.find(item => item.id === selected)?.name, currency: 'INR', region: 'IN' },
    sales_active: selected === 'first', inventory_configured: false,
  } }))
  await page.route('**/api/security/memberships', route => route.fulfill({ json: { memberships: [] } }))
  await page.route('**/api/onboarding/invitations', route => {
    expect(route.request().postDataJSON()).toEqual({ subject: 'synthetic-employee', role: 'analyst' })
    return route.fulfill({ status: 201, json: { code: 'a'.repeat(43), expires_at: '2026-12-06T12:00:00Z' } })
  })
  await page.goto('/settings')
  await expect(page.getByRole('heading', { name: 'Business onboarding' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Open sales and inventory imports' })).toBeVisible()
  await expect(page.getByText('Sales dataset · Active')).toBeVisible()
  await page.getByRole('textbox', { name: 'Verified gateway subject' }).fill('synthetic-employee')
  await page.getByRole('combobox', { name: 'Invitation role' }).selectOption('analyst')
  await page.getByRole('button', { name: 'Create invitation' }).click()
  await expect(page.getByLabel('Single-use invitation code')).toHaveValue('a'.repeat(43))
  await page.getByRole('combobox', { name: 'Switch workspace' }).selectOption('second')
  await expect(page.getByText('Sales dataset · Upload, validate and activate sales data.')).toBeVisible()
  await expect(page.getByRole('combobox', { name: 'Switch workspace' })).toHaveValue('second')
  await expect(page.getByLabel('Single-use invitation code')).toHaveCount(0)
})
