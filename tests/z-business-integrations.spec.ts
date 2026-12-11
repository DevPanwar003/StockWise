import { expect, test } from '@playwright/test'

test.use({ baseURL: async ({}, use) => { await use(process.env.STOCKWISE_TEST_URL) } })

test('review, correct and apply a product worksheet before staging a sales increment', async ({ page, request }) => {
  const header = 'date,sku,store,units\n'
  const upload = await request.post('/api/datasets', { headers: { 'Content-Type': 'text/csv', 'X-Filename': 'pilot.csv' },
    data: header + '2026-01-02,001,BLR-01,2\n' })
  expect(upload.status()).toBe(201)
  const base = await upload.json()
  const validate = await request.post('/api/datasets/' + base.id + '/validate', { data: { mapping: base.preview.suggested_mapping } })
  expect(validate.ok()).toBeTruthy()
  const checked = await validate.json()
  const activated = await request.post('/api/datasets/' + base.id + '/activate', { data: { report_id: checked.report_id, acknowledge_issues: true } })
  expect(activated.ok()).toBeTruthy()

  await page.goto('/data-center')
  const imports = page.getByRole('region', { name: 'Business imports' })
  await expect(imports).toBeVisible()
  await imports.getByLabel('Import type').selectOption('products')
  const file = imports.getByLabel('Business import CSV')
  const worksheet = (store: string) => ({ name: 'products.csv', mimeType: 'text/csv',
    buffer: Buffer.from('stock_code,product_id,store_id,unit\nBLR-A,001,' + store + ',each\n') })
  const preview = imports.getByRole('button', { name: 'Preview worksheet' })
  const apply = imports.getByRole('button', { name: 'Confirm and apply worksheet' })
  await file.setInputFiles(worksheet('wrong-store'))
  await preview.click()
  await expect(imports.getByText(/Record 2.*exactly match/)).toBeVisible()
  await expect(apply).toBeDisabled()
  await file.setInputFiles(worksheet('BLR-01'))
  await preview.click()
  await expect(imports.getByRole('region', { name: 'Reviewed worksheet records' })).toBeVisible()
  await apply.click()
  await expect(imports.getByText('Reviewed worksheet applied.')).toBeVisible()
  await expect(imports.getByText('products · v' + base.version + ' · 1 rows', { exact: false })).toBeVisible()

  await imports.getByLabel('Import type').selectOption('sales')
  await file.setInputFiles({ name: 'next.csv', mimeType: 'text/csv', buffer: Buffer.from(header + '2026-01-03,001,BLR-01,3\n') })
  await imports.getByRole('button', { name: 'Stage sales increment' }).click()
  await expect(page.getByText('Incremental sales inherit the column mapping from version ' + base.version + '.')).toBeVisible()
  expect((await (await request.get('/api/datasets')).json()).active.id).toBe(base.id)
})
