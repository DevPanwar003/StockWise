import { readFile } from 'node:fs/promises'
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
  await page.route('**/api/onboarding/readiness?store=BLR-01', route => route.fulfill({ json: {
    status: 'assessed', limit: 20, series: 1, stores: ['BLR-01'], storeless: 0, forecast_ready: 1,
    stock_available: 1, forecast_and_stock: 1, simulated_stock: 0, supplier_terms: 1, supplier_currencies: ['INR'],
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
  await page.getByText('Download CSV templates and validation guide').click()
  for (const [title, file] of [['Sales', 'sales'], ['Products', 'products'], ['Inventory', 'inventory'], ['Suppliers', 'suppliers']]) {
    const pending = page.waitForEvent('download')
    await page.getByRole('link', { name: title + ' CSV template' }).click()
    expect((await pending).suggestedFilename()).toBe(file + '-template.csv')
  }
  await page.getByText('Prepare an operator registration').click()
  await page.getByRole('textbox', { name: 'Business name', exact: true }).fill('Synthetic Bengaluru Shop')
  await page.getByRole('textbox', { name: 'Verified owner issuer' }).fill('fixture')
  await page.getByRole('textbox', { name: 'Verified owner subject' }).fill('pilot-owner')
  await page.getByRole('button', { name: 'Prepare registration file' }).click()
  const pendingRegistration = page.waitForEvent('download')
  await page.getByRole('link', { name: 'Download operator registration' }).click()
  const registration = await pendingRegistration
  expect(JSON.parse(await readFile((await registration.path())!, 'utf8'))).toMatchObject({
    name: 'Synthetic Bengaluru Shop', currency: 'INR', timezone: 'Asia/Kolkata', owner_subject: 'pilot-owner',
  })
  await page.getByRole('textbox', { name: 'Exact store ID' }).fill('BLR-01')
  await page.getByRole('button', { name: 'Assess readiness' }).click()
  await expect(page.getByText('BLR-01', { exact: true })).toBeVisible()
  await expect(page.getByText('1 of 1 · INR')).toBeVisible()
  await page.getByRole('textbox', { name: 'Verified gateway subject' }).fill('synthetic-employee')
  await page.getByRole('combobox', { name: 'Invitation role' }).selectOption('analyst')
  await page.getByRole('button', { name: 'Create invitation' }).click()
  await expect(page.getByLabel('Single-use invitation code')).toHaveValue('a'.repeat(43))
  await page.getByRole('combobox', { name: 'Switch workspace' }).selectOption('second')
  await expect(page.getByText('Sales dataset · Upload, validate and activate sales data.')).toBeVisible()
  await expect(page.getByRole('combobox', { name: 'Switch workspace' })).toHaveValue('second')
  await expect(page.getByLabel('Single-use invitation code')).toHaveCount(0)
})
