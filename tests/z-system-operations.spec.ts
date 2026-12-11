import { expect, test } from '@playwright/test'

test.use({ baseURL: async ({}, use) => { await use(process.env.STOCKWISE_TEST_URL) } })

test('operator can inspect health and release only an expired lease', async ({ page }) => {
  let released = false
  await page.route('**/api/auth/session', route => route.fulfill({ json: {
    authenticated: true, configured: true, demo: false, expires_at: null, role: 'owner',
    permissions: ['read', 'admin'], workspaces: [],
  } }))
  await page.route('**/api/onboarding', route => route.fulfill({ json: { business: null, sales_active: false, inventory_configured: false } }))
  await page.route('**/api/security/memberships', route => route.fulfill({ json: { memberships: [] } }))
  await page.route('**/api/system-operations', route => route.fulfill({ json: {
    checked_at: '2026-12-11T01:00:00Z', database: 'reachable',
    datasets: { versions: 3, bytes: 1024 ** 2 },
    limits: { dataset_versions: 250, dataset_bytes: 2 * 1024 ** 3, tenant_per_minute: 300, concurrent_writes: 4 },
    storage: { state: 'pressure', free_bytes: 1024 ** 2 },
    backup: { state: 'check_due' }, recovery_allowed: true,
    jobs: [
      { id: 10, job: 'Daily report', status: released ? 'retrying' : 'running', attempts: 1, duration_seconds: 321, lease_expired: !released, stalled: false },
      { id: 11, job: 'Monitoring', status: 'queued', attempts: 0, duration_seconds: null, lease_expired: false, stalled: true },
    ],
  } }))
  await page.route('**/api/system-operations/jobs/10/release', route => {
    expect(route.request().method()).toBe('POST')
    released = true
    return route.fulfill({ json: { status: 'retrying' } })
  })
  await page.goto('/settings')
  await expect(page.getByRole('heading', { name: 'System operations' })).toBeVisible()
  await expect(page.getByText('3 of 250')).toBeVisible()
  await expect(page.getByText('check due')).toBeVisible()
  await expect(page.getByText('Work is overdue.', { exact: false })).toBeVisible()
  await expect(page.getByRole('button', { name: /Release expired lease/ })).toHaveCount(1)
  await page.getByRole('button', { name: 'Release expired lease for job 10' }).click()
  await expect(page.getByText('Expired lease released. The scheduler controls retries.')).toBeVisible()
  await expect(page.getByRole('button', { name: /Release expired lease/ })).toHaveCount(0)
})
