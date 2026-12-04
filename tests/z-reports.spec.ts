import { expect, test } from '@playwright/test'
test.use({ baseURL: async ({}, use) => { await use(process.env.STOCKWISE_TEST_URL) } })

test('Report Center schedules, generates, prints and downloads a snapshot', async ({ page, request }) => {
  const day = new Date(Date.now() - 86_400_000).toISOString().slice(0, 10)
  const uploaded = await request.post('/api/datasets', { data:
    'date,sku,store,units,price,inventory\n' + day + ',0055,North,5,4,30\n',
    headers: { 'Content-Type': 'text/csv', 'X-Filename': 'reports-fixture.csv' } })
  expect(uploaded.status()).toBe(201)
  const draft = await uploaded.json()
  const checked = await request.post('/api/datasets/' + draft.id + '/validate', { data: { mapping: draft.preview.suggested_mapping } })
  expect((await request.post('/api/datasets/' + draft.id + '/activate', { data: {
    report_id: (await checked.json()).report_id, acknowledge_issues: true,
  } })).ok()).toBeTruthy()
  await page.goto('/reports')
  await page.getByLabel('Report product ID').fill('0055')
  await page.getByLabel('Report currency').fill('USD')
  await page.getByLabel('Recorded sales use this currency').check()
  await page.getByLabel('Enable report schedule').check()
  await page.getByRole('button', { name: 'Save report schedule' }).click()
  await expect(page.getByText('Schedule saved.')).toBeVisible()
  await page.getByRole('button', { name: 'Generate now' }).click()
  const history = page.getByRole('region', { name: 'Report history' })
  await expect(history.getByRole('button', { name: 'Open report' })).toBeVisible({ timeout: 15_000 })
  await history.getByRole('button', { name: 'Open report' }).click()
  const preview = page.getByRole('article', { name: 'Report preview' })
  await expect(preview.getByText('20.00 USD', { exact: true })).toBeVisible()
  const tableRegion = preview.getByRole('region', { name: 'Business metrics table' })
  await tableRegion.focus()
  await expect(tableRegion).toBeFocused()
  await expect(tableRegion.getByRole('columnheader', { name: 'Metric', exact: true })).toHaveCSS('position', 'sticky')
  for (const width of [1440, 390, 320]) {
    await page.setViewportSize({ width, height: 850 })
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
  }
  const href = await preview.getByRole('link', { name: 'Download report CSV' }).getAttribute('href')
  expect(href).toBeTruthy()
  const csv = await request.get(href!)
  expect(csv.headers()['content-disposition']).toContain('attachment')
  expect(await csv.text()).toContain('"Recorded revenue",20,"recorded"')
  await page.emulateMedia({ media: 'print' })
  await expect(preview).toBeVisible()
  await expect(history).toBeHidden()
  await page.emulateMedia({ media: 'screen' })
  await page.reload()
  await expect(page.getByLabel('Report product ID')).toHaveValue('0055')
  await expect(history.getByRole('button', { name: 'Open report' })).toBeVisible()
})
