import { expect, test } from '@playwright/test'

test.use({ baseURL: async ({}, use) => { await use(process.env.STOCKWISE_TEST_URL) } })

test('workspace operator sets a plan and explicitly confirms a manual billing reference', async ({ page }) => {
  let revision = 0
  let confirmed = false
  let recorded = false
  await page.route('**/api/auth/session', route => route.fulfill({ json: {
    authenticated: true, configured: true, demo: false, expires_at: null, role: 'owner',
    permissions: ['read', 'admin'], workspaces: [],
  } }))
  await page.route('**/api/onboarding', route => route.fulfill({ json: { business: null, sales_active: false, inventory_configured: false } }))
  await page.route('**/api/security/memberships', route => route.fulfill({ json: { memberships: [] } }))
  await page.route('**/api/system-operations', route => route.fulfill({ status: 403, json: {} }))
  await page.route('**/api/subscription', route => {
    if (route.request().method() === 'PUT') {
      expect(route.request().postDataJSON()).toEqual({ expected_revision: 0, plan: 'starter', state: 'trial', valid_until: '2099-01-01' })
      revision += 1
    }
    return route.fulfill({ json: {
      subscription: { plan: revision ? 'starter' : null, state: revision ? 'trial' : 'unassigned', configured_state: 'trial', revision, valid_until: revision ? '2099-01-01' : null },
      usage: { users: 1, stores: null, products: null, dataset_rows: null, training_jobs: 0, storage_bytes: 0, scheduled_reports: 0 },
      limits: revision ? { users: 3, stores: 1, products: 100, dataset_rows: 10000, training_jobs: 10, storage_bytes: 1024, scheduled_reports: 1,
        training: true, planning: true, reporting: true } : null,
      can_manage: true, plans: ['starter', 'professional', 'enterprise'],
      billing: recorded ? [{ id: 'synthetic-bill', reference: 'PILOT-001', amount: '125.50', currency: 'INR',
        period_start: '2026-12-01', period_end: '2026-12-31', payment_status: confirmed ? 'operator_confirmed' : 'unconfirmed' }] : [],
    } })
  })
  await page.route('**/api/subscription/billing', route => {
    expect(route.request().postDataJSON()).toEqual({ reference: 'PILOT-001', amount: '125.50', currency: 'INR',
      period_start: '2026-12-01', period_end: '2026-12-31' })
    recorded = true
    return route.fulfill({ status: 201, json: {} })
  })
  await page.route('**/api/subscription/billing/synthetic-bill/confirm', route => {
    expect(route.request().method()).toBe('PUT')
    confirmed = true
    return route.fulfill({ json: {} })
  })
  await page.goto('/settings')
  const panel = page.getByRole('region', { name: 'Subscription and usage' })
  await expect(panel.getByText(/No commercial plan assigned/)).toBeVisible()
  await panel.getByLabel('UTC access end date').fill('2099-01-01')
  await panel.getByRole('button', { name: 'Save subscription' }).click()
  await expect(panel.getByText('1 of 3', { exact: true })).toBeVisible()
  await panel.getByLabel('Reference', { exact: true }).fill('PILOT-001')
  await panel.getByLabel('Amount', { exact: true }).fill('125.50')
  await panel.getByLabel('Currency code').selectOption('INR')
  await panel.getByLabel('Period start').fill('2026-12-01')
  await panel.getByLabel('Period end').fill('2026-12-31')
  await panel.getByRole('button', { name: 'Record billing reference' }).click()
  await expect(panel.getByText(/125\.50 INR/)).toBeVisible()
  await panel.getByRole('button', { name: 'Review payment confirmation' }).click()
  await panel.getByRole('button', { name: 'Confirm recorded payment' }).click()
  await expect(panel.getByText(/Operator confirmed/)).toBeVisible()
})
