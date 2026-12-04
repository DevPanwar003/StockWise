import { expect, test } from '@playwright/test'
test.use({ baseURL: async ({}, use) => { await use(process.env.STOCKWISE_TEST_URL) } })

test('command center applies exact scope and shows evidence coverage', async ({ page, request }) => {
  const uploaded = await request.post('/api/datasets', { data:
    'date,sku,store,units,price,inventory\n2025-01-01,0001,North,4,3,20\n2025-01-01,0001,South,9,3,40\n',
    headers: { 'Content-Type': 'text/csv', 'X-Filename': 'command-center-fixture.csv' } })
  expect(uploaded.status()).toBe(201)
  const draft = await uploaded.json()
  const checked = await request.post('/api/datasets/' + draft.id + '/validate', { data: { mapping: draft.preview.suggested_mapping } })
  expect((await request.post('/api/datasets/' + draft.id + '/activate', { data: {
    report_id: (await checked.json()).report_id, acknowledge_issues: true,
  } })).ok()).toBeTruthy()
  await page.setViewportSize({ width: 390, height: 840 })
  await page.goto('/command-center')
  await expect(page.getByRole('heading', { name: 'Business Command Center' })).toBeVisible()
  await page.getByLabel('Exact store ID').fill('North')
  await page.getByLabel('Reporting currency').fill('USD')
  await page.getByLabel('Source sales use this currency').check()
  await page.getByRole('button', { name: 'Apply filters' }).click()
  const kpis = page.getByRole('region', { name: 'Executive metrics' })
  await expect(kpis.getByText('12.00 USD')).toBeVisible()
  const evidence = page.getByRole('region', { name: 'Series evidence' })
  await expect(evidence.getByText('North', { exact: true })).toBeVisible()
  await expect(evidence.getByText('South', { exact: true })).toHaveCount(0)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await page.getByRole('link', { name: 'Open Alert Center' }).click()
  await page.getByLabel('Exact store ID').fill('North')
  await page.getByRole('button', { name: 'Evaluate now' }).click()
  await expect(page.getByText(/1 opened/)).toBeVisible()
  await page.getByRole('button', { name: 'stale evidence' }).click()
  await page.getByLabel('Transition reason').fill('Browser fixture reviewed')
  await page.getByRole('button', { name: 'Save transition' }).click()
  await expect(page.getByText(/local operator · acknowledged · Browser fixture reviewed/)).toBeVisible()
})
