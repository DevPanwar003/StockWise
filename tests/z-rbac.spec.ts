import { expect, test } from '@playwright/test'

test.use({ baseURL: async ({}, use) => { await use(process.env.STOCKWISE_TEST_URL) } })

for (const role of ['viewer', 'owner']) {
  test(`${role} workspace navigation and access controls follow verified permissions`, async ({ page }) => {
    const owner = role === 'owner'
    await page.route('**/api/auth/session', route => route.fulfill({ json: {
      authenticated: true, configured: true, demo: false, expires_at: null, role,
      permissions: owner ? ['read', 'data', 'plan', 'admin', 'approve', 'schedule'] : ['read'],
    } }))
    await page.route('**/api/security/memberships', route => {
      const body = route.request().postDataJSON()
      return route.request().method() === 'PUT' ? route.fulfill({ json: body }) :
        route.fulfill({ json: { memberships: [{ subject: 'synthetic-member', role: 'viewer', enabled: true }] } })
    })
    await page.goto('/settings')
    await expect(page.getByText('Workspace role', { exact: true })).toBeVisible()
    const navigation = page.getByRole('navigation', { name: 'Main navigation' })
    const data = navigation.getByRole('link', { name: 'Data Center' })
    if (owner) {
      await expect(data).toBeVisible()
      await expect(page.getByRole('heading', { name: 'Workspace access' })).toBeVisible()
      await page.getByRole('button', { name: 'Edit synthetic-member' }).click()
      await page.getByRole('combobox', { name: 'Workspace role', exact: true }).selectOption('analyst')
      await page.getByRole('button', { name: 'Save membership' }).click()
      await expect(page.getByText('Workspace membership updated.', { exact: false })).toBeVisible()
    } else {
      await expect(data).toHaveCount(0)
      await expect(page.getByRole('heading', { name: 'Workspace access' })).toHaveCount(0)
      await page.goto('/replenishment')
      await expect(page.getByText('Your workspace role cannot open this workflow.')).toBeVisible()
      await page.goto('/decisions')
      await expect(page.getByRole('heading', { name: 'Decision inbox' })).toBeVisible()
      await expect(page.getByRole('button', { name: 'Preview evidence' })).toHaveCount(0)
    }
  })
}
