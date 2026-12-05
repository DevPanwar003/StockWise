import { expect, test } from '@playwright/test'
test.use({ baseURL: async ({}, use) => { await use(process.env.STOCKWISE_TEST_URL) } })

test('Settings persist independent display preferences and keep currency provenance', async ({ page, request }) => {
  const upload = await request.post('/api/datasets', {
    data: 'date,sku,units\n2025-01-01,0042,25\n',
    headers: { 'Content-Type': 'text/csv', 'X-Filename': 'settings-fixture.csv' },
  })
  expect(upload.status()).toBe(201)
  const draft = await upload.json()
  const validated = await request.post('/api/datasets/' + draft.id + '/validate', {
    data: { mapping: draft.preview.suggested_mapping },
  })
  expect((await request.post('/api/datasets/' + draft.id + '/activate', {
    data: { report_id: (await validated.json()).report_id, acknowledge_issues: true },
  })).ok()).toBeTruthy()

  await page.goto('/settings')
  const info = page.getByRole('region', { name: 'Workspace information' })
  await expect(info.getByText(/settings-fixture\.csv/)).toBeVisible()
  await expect(info.getByText('v0.7.1-rc.1', { exact: true })).toBeVisible()
  await page.getByLabel('Workspace display name').fill('Regional planning')
  await page.getByLabel('Theme', { exact: true }).selectOption('light')
  await page.getByLabel('Display locale').selectOption('en-IN')
  await page.getByLabel('Date format').selectOption('iso')
  await page.getByLabel('Number grouping').selectOption('indian')
  await page.getByLabel('Display timezone').selectOption('Asia/Kolkata')
  await page.getByRole('button', { name: 'Save display preferences' }).click()
  await expect(page.getByText('Display preferences saved.')).toBeVisible()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
  await expect(info.getByText('12,34,567.89 INR', { exact: true })).toBeVisible()
  await expect(info.getByText('12,34,567.89 USD', { exact: true })).toBeVisible()
  await expect(info.getByText(/2026-12-04 05:30:00/)).toBeVisible()

  await page.reload()
  await expect(page.getByLabel('Workspace display name')).toHaveValue('Regional planning')
  await expect(page.getByLabel('Display locale')).toHaveValue('en-IN')
  await expect(page.getByLabel('Date format')).toHaveValue('iso')
  await expect(page.getByLabel('Display timezone')).toHaveValue('Asia/Kolkata')
  await expect(page.getByLabel('Number grouping')).toHaveValue('indian')
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
  await page.getByRole('button', { name: 'Switch to dark theme' }).click()
  await expect(page.getByLabel('Theme', { exact: true })).toHaveValue('dark')

  await page.getByLabel('Number grouping').selectOption('international')
  await page.getByLabel('Display timezone').selectOption('UTC')
  await page.getByRole('button', { name: 'Save display preferences' }).click()
  await expect(info.getByText('1,234,567.89 INR', { exact: true })).toBeVisible()
  await expect(info.getByText(/2026-12-04 00:00:00/)).toBeVisible()
  for (const width of [1440, 390, 320]) {
    await page.setViewportSize({ width, height: 850 })
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
  }
  await page.getByRole('link', { name: 'Reporting schedules' }).click()
  await expect(page.getByLabel('Run time (UTC)')).toBeVisible()
  await expect(page).toHaveURL(/reports#report-schedule$/)
})
