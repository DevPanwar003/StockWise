import { expect, test } from '@playwright/test'
test.use({ baseURL: async ({}, use) => { await use(process.env.STOCKWISE_TEST_URL) } })

test('decision center records intent from real observed drift and updates the dashboard', async ({ page, request }) => {
  const now = Date.now()
  const rows = Array.from({ length: 56 }, (_, i) =>
    new Date(now - (55 - i) * 86400000).toISOString().slice(0, 10) + ',0042,North,' + (i < 28 ? 5 : 20))
  const upload = await request.post('/api/datasets', { data: ['date,sku,store,units', ...rows].join('\n'),
    headers: { 'Content-Type': 'text/csv', 'X-Filename': 'decision-fixture.csv' } })
  expect(upload.status()).toBe(201)
  const draft = await upload.json()
  const checked = await request.post('/api/datasets/' + draft.id + '/validate', { data: { mapping: draft.preview.suggested_mapping } })
  expect((await request.post('/api/datasets/' + draft.id + '/activate', { data: {
    report_id: (await checked.json()).report_id, acknowledge_issues: true,
  } })).ok()).toBeTruthy()

  await page.goto('/command-center')
  await expect(page.getByText('0 pending in this product and store scope.')).toBeVisible()
  await page.getByRole('link', { name: 'Open Decision Center' }).click()
  await page.getByLabel('Proposal type').selectOption('model_review')
  await page.getByLabel('Proposal product ID').fill('0042')
  await page.getByLabel('Proposal store ID').fill('North')
  await page.getByRole('button', { name: 'Preview evidence' }).click()
  await page.getByRole('button', { name: 'Submit proposal' }).click()
  await expect(page.getByText('Proposal submitted.')).toBeVisible()
  await page.goto('/command-center')
  await expect(page.getByText('1 pending in this product and store scope.')).toBeVisible()
  await page.getByRole('link', { name: 'Open Decision Center' }).click()
  await page.getByRole('button', { name: 'Model review' }).click()
  await page.getByLabel('Decision reason').fill('Review the observed change before choosing a model')
  await page.getByRole('button', { name: 'Approve intent' }).click()
  await expect(page.getByText('Decision approved.')).toBeVisible()
  await expect(page.getByText(/approved · .*Review the observed change/)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Approve intent' })).toHaveCount(0)
  await page.getByLabel('Decision state').selectOption('pending')
  await page.getByRole('button', { name: 'Apply decision filters' }).click()
  await expect(page.getByText('No decisions match these filters.')).toBeVisible()
})
