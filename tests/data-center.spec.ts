import { readFile } from 'node:fs/promises'
import { expect, test } from '@playwright/test'

test.use({ baseURL: async ({}, use) => { await use(process.env.STOCKWISE_TEST_URL) } })

test('uploads a real CSV, maps a custom header, reviews issues, and activates across reloads', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 840 })
  await page.goto('/demand-analytics')
  await expect(page.getByRole('heading', { name: 'No active dataset' })).toBeVisible()
  await page.goto('/data-center')
  await expect(page.getByText('No active dataset')).toBeVisible()
  const fileInput = page.getByLabel('CSV file', { exact: true })
  await fileInput.setInputFiles({ name: 'wrong.csv', mimeType: 'text/csv', buffer: Buffer.from('a,b\n1\n') })
  await expect(page.getByRole('alert')).toContainText('CSV record 2 has 1 fields')
  await fileInput.setInputFiles({
    name: 'retail-january.csv', mimeType: 'text/csv',
    buffer: Buffer.from('day,sku,volume,store,price,balance\n2025-01-01,A1,2,North,5,12\n2025-01-03,a1,4,north,6,10\n2025-01-03,a1,4,north,6,10\ninvalid,A2,-1,South,no,0\n'),
  })
  await expect(page.getByRole('heading', { name: 'CSV preview' })).toBeVisible()
  await expect(page.getByRole('combobox', { name: 'Date Required', exact: true })).toHaveValue('day')
  await expect(page.getByRole('combobox', { name: 'Product ID Required', exact: true })).toHaveValue('sku')
  await page.getByRole('button', { name: 'Validate and profile' }).click()
  await expect(page.getByRole('alert')).toContainText('Map the required fields: Units sold.')
  await page.getByRole('combobox', { name: 'Units sold Required' }).selectOption('volume')
  await page.getByRole('button', { name: 'Validate and profile' }).click()
  await expect(page.getByRole('heading', { name: 'Validation and quality report' })).toBeVisible()
  await expect(page.getByText('3 of 4 records meet the required field rules.', { exact: false })).toBeVisible()
  await expect(page.getByText('Observed date range · 2025-01-01 to 2025-01-03')).toBeVisible()
  const duplicates = page.getByRole('row', { name: /Duplicate records/ })
  await duplicates.getByText('View 1 example').click()
  await expect(duplicates.getByText('Same fields as CSV record 3.')).toBeVisible()
  await expect(page.getByRole('row', { name: /Negative sales/ })).toBeVisible()
  await page.getByRole('combobox', { name: 'Source column' }).selectOption('volume')
  await expect(page.getByText('Valid values in numeric bins')).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await page.getByRole('button', { name: 'Review activation' }).click()
  const confirmation = page.getByRole('button', { name: 'Confirm and activate' })
  await expect(confirmation).toBeDisabled()
  const downloadEvent = page.waitForEvent('download')
  await page.getByRole('link', { name: 'Download original CSV' }).click()
  expect((await downloadEvent).suggestedFilename()).toBe('retail-january.csv')
  await page.getByRole('checkbox', { name: /I reviewed/ }).check()
  await confirmation.click()
  await expect(page.getByRole('heading', { name: 'Dataset activated' })).toBeVisible()
  await page.reload()
  await page.getByRole('button', { name: /Active version · v1/ }).click()
  await expect(page.getByRole('heading', { name: 'Validation and quality report' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Edit mapping' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Remap as new version' }).click()
  await expect(page.getByRole('combobox', { name: 'Units sold Required' })).toHaveValue('volume')
  await expect(page.getByText(/balance \(65% name match\)/)).toBeVisible()
  await page.getByRole('combobox', { name: /Inventory Optional/ }).selectOption('balance')
  await page.getByRole('button', { name: 'Validate and profile' }).click()
  await expect(page.getByText('On-hand stock mapped to balance.')).toBeVisible()
  await page.getByRole('button', { name: 'Review activation' }).click()
  await page.getByRole('checkbox', { name: /I reviewed/ }).check()
  await confirmation.click()
  await expect(page.getByRole('heading', { name: 'Dataset activated' })).toBeVisible()
  await page.goto('/inventory-risk')
  const inventory = page.getByRole('region', { name: 'Inventory risk data' })
  await expect(inventory.getByRole('row').filter({ hasText: 'a1' }).getByText('Observed', { exact: true })).toBeVisible()
})



test('accepts a dropped CSV and activates a clean report without acknowledgement', async ({ page }) => {
  await page.goto('/data-center')
  const payload = await page.evaluateHandle(() => {
    const transfer = new DataTransfer()
    transfer.items.add(new File(['date,sku,units_sold\n2025-01-01,SKU1,6\n2025-01-02,SKU2,8\n'], 'clean.csv', { type: 'text/csv' }))
    return transfer
  })
  const dropzone = page.getByRole('heading', { name: 'Drag and drop your CSV here' }).locator('..')
  await dropzone.dispatchEvent('dragover', { dataTransfer: payload })
  await dropzone.dispatchEvent('drop', { dataTransfer: payload })
  await payload.dispose()
  await expect(page.getByRole('heading', { name: 'CSV preview' })).toBeVisible()
  await page.getByRole('button', { name: 'Validate and profile' }).click()
  await expect(page.getByText('No findings for the checks run.')).toBeVisible()
  await page.getByRole('button', { name: 'Review activation' }).click()
  await expect(page.getByRole('checkbox')).toHaveCount(0)
  await page.getByRole('button', { name: 'Confirm and activate' }).click()
  await expect(page.getByRole('heading', { name: 'Dataset activated' })).toBeVisible()
  await expect(page.getByRole('button', { name: /Active version.*clean\.csv/ })).toBeVisible()
  await page.goto('/inventory-risk')
  await expect(page.getByText(/active CSV has no mapped or recognized on-hand stock column/)).toBeVisible()
  await expect(page.getByRole('region', { name: 'Inventory risk data' }).getByRole('cell', { name: 'Stock unavailable', exact: true })).toHaveCount(2)
})


test('Demand Analytics uses the activated CSV and drills through category, store, and product', async ({ page, request }) => {
  const csv = [
    'date,sku,units_sold,store,category,price',
    '2025-01-01,P1,2,North,Food,5',
    '2025-01-03,P1,4,South,Food,',
    '2025-01-04,P2,6,North,Food,2',
    '2025-01-05,X,10,South,Drinks,3',
    '2025-01-09,Y,30,North,Drinks,1',
  ].join('\n')
  const upload = await request.post('/api/datasets', {
    data: csv, headers: { 'Content-Type': 'text/csv', 'X-Filename': 'analytics-sales.csv' },
  })
  expect(upload.status()).toBe(201)
  const draft = await upload.json()
  const validation = await request.post(`/api/datasets/${draft.id}/validate`, { data: { mapping: draft.preview.suggested_mapping } })
  expect(validation.ok()).toBeTruthy()
  const reviewed = await validation.json()
  const activation = await request.post(`/api/datasets/${draft.id}/activate`, {
    data: { report_id: reviewed.report_id, acknowledge_issues: true },
  })
  expect(activation.ok()).toBeTruthy()

  await page.setViewportSize({ width: 390, height: 840 })
  await page.goto('/demand-analytics')
  await expect(page.getByText('analytics-sales.csv', { exact: true })).toBeVisible()
  const metric = (label: string) => page.getByRole('article').filter({ has: page.getByRole('heading', { name: label, exact: true }) })
  await expect(metric('Units sold')).toContainText('52')
  await expect(metric('Recorded revenue')).toContainText('82.00')
  await expect(metric('Recorded revenue')).toContainText('4 of 5 records priced')
  await expect(page.getByRole('heading', { name: 'Demand variability' })).toBeVisible()
  await expect(page.getByText('Seasonality evidence is limited')).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)

  await page.getByRole('region', { name: 'Category comparison data' }).getByRole('button', { name: 'Food' }).click()
  await expect(metric('Units sold')).toContainText('12')
  await page.getByRole('region', { name: 'Store comparison data' }).getByRole('button', { name: 'North' }).click()
  await expect(metric('Units sold').locator('strong')).toHaveText('8')
  await page.getByRole('button', { name: 'Product All products' }).click()
  await page.getByRole('textbox', { name: 'Search product options' }).fill('p1')
  await page.getByRole('group', { name: 'Product options' }).getByRole('button', { name: 'P1', exact: true }).click()
  await expect(metric('Units sold').locator('strong')).toHaveText('2')
  await expect(page.getByRole('region', { name: 'Top-performing products data' }).getByRole('button', { name: 'P2' })).toHaveCount(0)

  await page.getByLabel('Start date').fill('2025-01-03')
  await page.getByRole('button', { name: 'Apply dates' }).click()
  await expect(page.getByRole('heading', { name: 'No sales records match' })).toBeVisible()
  await page.getByRole('button', { name: 'Clear selection' }).click()
  await expect(metric('Units sold').locator('strong')).toHaveText('52')
  await page.getByRole('combobox', { name: 'Trend interval' }).selectOption('week')
  await page.getByText('Inspect trend data', { exact: true }).click()
  const week = page.getByRole('row', { name: /2025-01-01 to 2025-01-05/ })
  await expect(week).toContainText('22')
  await week.getByRole('button', { name: 'Inspect records from 2025-01-01' }).click()
  const records = page.getByRole('region', { name: 'Source records table' })
  await expect(records.getByRole('row')).toHaveCount(5)
  await expect(records.getByText('2025-01-09')).toHaveCount(0)
})




test('Statistical Intelligence Lab reports a reproducible promotion comparison from uploaded sales', async ({ page, request }) => {
  const rows = ['date,sku,units,store,category,price,promo']
  for (let i = 0; i < 8; i++) {
    rows.push(`2025-01-03,P${i},2,S${i},Food,5,no`, `2025-01-04,P${i},5,S${i},Food,4,yes`)
  }
  const upload = await request.post('/api/datasets', { data: rows.join('\n'),
    headers: { 'Content-Type': 'text/csv', 'X-Filename': 'promotion-study.csv' } })
  expect(upload.status()).toBe(201)
  const draft = await upload.json()
  const review = await request.post(`/api/datasets/${draft.id}/validate`, { data: { mapping: draft.preview.suggested_mapping } })
  expect(review.ok()).toBeTruthy()
  const report = await review.json()
  const activation = await request.post(`/api/datasets/${draft.id}/activate`, {
    data: { report_id: report.report_id, acknowledge_issues: true },
  })
  expect(activation.ok()).toBeTruthy()
  await page.setViewportSize({ width: 390, height: 840 })
  await page.goto('/statistical-lab')
  const promotion = page.getByRole('region', { name: 'Promotion vs. non-promotion' })
  await expect(promotion.getByText('Exact paired sign test', { exact: true })).toBeVisible()
  await expect(page.getByRole('navigation', { name: 'Statistical studies' }).getByRole('link', { name: 'Category comparison' })).toBeVisible()
  await expect(page.getByRole('group', { name: 'Recorded units by category' })).toBeVisible()
  for (const width of [1440, 390, 320]) {
    await page.setViewportSize({ width, height: 840 })
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
  }
  await expect(promotion.getByText('0.0078', { exact: true })).toBeVisible()
  await expect(promotion.getByText(/95% CI/)).toBeVisible()
  await expect(promotion.getByText('100%', { exact: true })).toBeVisible()
  await promotion.getByText('Data, method, assumptions, and limitations').click()
  await expect(promotion.getByText(/does not establish a causal effect/)).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Correlation analysis' })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await page.getByLabel('Start date').fill('2025-01-04')
  await page.getByRole('button', { name: 'Apply dates' }).click()
  await expect(promotion.getByText('Descriptive', { exact: true })).toBeVisible()
  await page.goto('/promotion-lab')
  await expect(page.getByRole('heading', { name: 'Promotion Lab', exact: true })).toBeVisible()
  await expect(page.getByRole('region', { name: 'Promotion vs. non-promotion' }).getByText('0.0078', { exact: true })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Correlation analysis' })).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'View all statistical studies' })).toBeVisible()
})



test('Feature Engineering Studio separates labels and keeps a fixed future cutoff', async ({ page, request }) => {
  const csv = [
    'date,sku,store,units,price,discount,promo,category',
    '2025-01-01,A,N,10,5,0.15,no,Food',
    '2025-01-02,A,N,20,6,0.2,yes,Food',
    '2025-01-03,A,N,900,99,0.9,no,Drinks',
  ].join('\n')
  const uploaded = await request.post('/api/datasets', { data: csv,
    headers: { 'Content-Type': 'text/csv', 'X-Filename': 'features.csv' } })
  expect(uploaded.status()).toBe(201)
  const draft = await uploaded.json()
  const validated = await request.post(`/api/datasets/${draft.id}/validate`, { data: { mapping: draft.preview.suggested_mapping } })
  expect(validated.ok()).toBeTruthy()
  const review = await validated.json()
  const activated = await request.post(`/api/datasets/${draft.id}/activate`, {
    data: { report_id: review.report_id, acknowledge_issues: true },
  })
  expect(activated.ok()).toBeTruthy()

  await page.setViewportSize({ width: 390, height: 840 })
  await page.goto('/feature-studio')
  await expect(page.getByText('features.csv', { exact: true })).toBeVisible()
  const table = page.getByRole('region', { name: 'Engineered feature data' })
  const third = table.getByRole('row').filter({ has: page.getByRole('rowheader', { name: '2025-01-03', exact: true }) })
  await expect(third.getByRole('cell', { name: '20', exact: true })).toBeVisible()
  await expect(third.getByRole('cell', { name: '900', exact: true })).toBeVisible()
  const coverage = page.getByRole('region', { name: 'Feature availability data' })
  await expect(coverage.getByRole('row').filter({ hasText: 'lag_1' }).filter({ hasText: '66.7%' })).toHaveCount(1)
  await expect(third.getByRole('rowheader', { name: '2025-01-03' })).toHaveCSS('position', 'sticky')
  await expect(page.getByText('Unconfigured sources', { exact: true })).toBeVisible()
  for (const width of [1440, 390, 320]) {
    await page.setViewportSize({ width, height: 840 })
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
  }

  await page.getByRole('button', { name: 'Future preview', exact: true }).click()
  await page.getByLabel('As-of date').fill('2025-01-02')
  await page.getByLabel('Horizon (days)').fill('2')
  await page.getByLabel('Product ID', { exact: true }).fill('A')
  await page.getByLabel('Store ID', { exact: true }).fill('N')
  await page.getByRole('button', { name: 'Generate features' }).click()
  await expect(table.getByRole('columnheader', { name: 'Observed target' })).toHaveCount(0)
  await expect(third.getByRole('cell', { name: '20', exact: true })).toBeVisible()
  const fourth = table.getByRole('row').filter({ has: page.getByRole('rowheader', { name: '2025-01-04', exact: true }) })
  await expect(fourth.getByRole('cell', { name: '900', exact: true })).toHaveCount(0)
  await page.getByRole('button', { name: 'Business context' }).click()
  await expect(fourth.getByRole('cell', { name: '0.2', exact: true })).toBeVisible()
  await expect(fourth.getByRole('cell', { name: 'Drinks', exact: true })).toHaveCount(0)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
})


test('Saved models drive forecasts, risk, and a budget-checked purchase plan', async ({ page, request }) => {
  const csv = ['date,sku,units,store,category,Closing Stock']
  for (let i = 0; i < 35; i++) {
    const day = new Date(Date.UTC(2025, 0, i + 1)).toISOString().slice(0, 10)
    csv.push(`${day},SKU-01,${10 + i % 7},North,Food,40`)
  }
  csv.push('2025-01-01,SKU-02,2,North,Drinks,')
  const uploaded = await request.post('/api/datasets', { data: csv.join('\n'),
    headers: { 'Content-Type': 'text/csv', 'X-Filename': 'forecast-training.csv' } })
  expect(uploaded.status()).toBe(201)
  const draft = await uploaded.json()
  const validated = await request.post(`/api/datasets/${draft.id}/validate`, { data: { mapping: draft.preview.suggested_mapping } })
  expect(validated.ok()).toBeTruthy()
  const review = await validated.json()
  const activated = await request.post(`/api/datasets/${draft.id}/activate`, {
    data: { report_id: review.report_id, acknowledge_issues: true },
  })
  expect(activated.ok()).toBeTruthy()

  await page.setViewportSize({ width: 390, height: 840 })
  await page.goto('/model-lab')
  await expect(page.getByText('forecast-training.csv', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Store All stores' }).click()
  await page.getByRole('group', { name: 'Store options' }).getByRole('button', { name: 'North', exact: true }).click()
  await page.getByRole('button', { name: 'Product All products' }).click()
  await page.getByRole('group', { name: 'Product options' }).getByRole('button', { name: 'SKU-01', exact: true }).click()
  await page.getByRole('button', { name: 'Train models' }).click()
  const leaderboard = page.getByRole('region', { name: 'Model metrics' })
  const seasonal = leaderboard.getByRole('row').filter({ hasText: 'Seasonal naive' })
  await expect(seasonal.getByText('Validation leader')).toBeVisible({ timeout: 15000 })
  await expect(leaderboard.getByRole('row').filter({ hasText: 'Random forest' }).getByText('Ineligible')).toBeVisible()
  await page.getByRole('group', { name: 'Metrics window' }).getByRole('button', { name: 'Holdout test' }).click()
  await expect(page.getByText('2025-01-29 to 2025-02-04 · 7 shared observed dates')).toBeVisible()
  await seasonal.getByRole('button', { name: 'Select Seasonal naive' }).click()
  const forecast = page.getByRole('region', { name: 'Selected model forecast' })
  await expect(forecast.getByText(/10 units · 2025-02-05/)).toBeVisible()
  await expect(page.getByText('Run configuration and interval evidence')).toBeVisible()
  for (const width of [1440, 390, 320]) {
    await page.setViewportSize({ width, height: 840 })
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
  }
  await page.setViewportSize({ width: 390, height: 840 })
  await page.getByText('Inspect backtest observations').click()
  await expect(page.getByRole('region', { name: 'Backtest observations' }).getByRole('row')).toHaveCount(8)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await page.reload()
  await page.getByRole('button', { name: 'Open run' }).click()
  await expect(forecast.getByText(/10 units · 2025-02-05/)).toBeVisible()

  await page.goto('/forecast-studio')
  await page.getByRole('button', { name: 'Category All categories' }).click()
  await page.getByRole('group', { name: 'Category options' }).getByRole('button', { name: 'Food', exact: true }).click()
  await page.getByRole('button', { name: 'Store All stores' }).click()
  await page.getByRole('group', { name: 'Store options' }).getByRole('button', { name: 'North', exact: true }).click()
  await page.getByRole('button', { name: 'Product All products' }).click()
  await page.getByRole('group', { name: 'Product options' }).getByRole('button', { name: 'SKU-01', exact: true }).click()
  const generate = page.getByRole('button', { name: 'Generate forecast' })
  await expect(generate).toBeEnabled()
  await page.getByRole('combobox', { name: 'Forecast horizon' }).selectOption('14')
  await generate.click()
  const daily = page.getByRole('region', { name: 'Daily forecast data' })
  await expect(daily.getByRole('row')).toHaveCount(15)
  const total = page.getByRole('article').filter({ has: page.getByRole('heading', { name: 'Total predicted demand' }) })
  await expect(total).toContainText('182')
  await page.getByRole('button', { name: 'Save forecast for planning' }).click()
  await expect(page.getByRole('status').filter({ hasText: 'Saved for Inventory Risk and Replenishment' })).toBeVisible()
  await daily.getByRole('button', { name: 'Inspect forecast for 2025-02-12' }).click()
  await expect(daily.getByText('predicted', { exact: true })).toHaveCount(2)
  const csvDownload = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Download CSV' }).click()
  const csvPath = await (await csvDownload).path()
  const exported = await readFile(csvPath, 'utf8')
  expect(exported).toContain('2025-02-05,1,10,,')
  expect(exported.trim().split('\n')).toHaveLength(15)

  const svgDownload = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Export SVG' }).click()
  const svgPath = await (await svgDownload).path()
  const svg = await readFile(svgPath, 'utf8')
  expect(svg).toContain('StockWise demand forecast')
  expect(await page.evaluate(value => new DOMParser().parseFromString(value, 'image/svg+xml').documentElement.localName, svg)).toBe('svg')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)

  const modelPicker = page.getByRole('combobox', { name: 'Saved model' })
  const naiveOption = await modelPicker.getByRole('option', { name: /^Naive ·/ }).getAttribute('value')
  await modelPicker.selectOption(naiveOption!)
  await expect(total).toHaveCount(0)
  await generate.click()
  await expect(total).toContainText('224')

  await page.getByRole('button', { name: 'Category Food' }).click()
  await page.getByRole('group', { name: 'Category options' }).getByRole('button', { name: 'Drinks', exact: true }).click()
  await expect(total).toHaveCount(0)
  await page.getByRole('button', { name: 'Product All products' }).click()
  await page.getByRole('group', { name: 'Product options' }).getByRole('button', { name: 'SKU-02', exact: true }).click()
  await expect(page.getByText(/This series has 1 observed day/)).toBeVisible()
  await expect(generate).toBeDisabled()


  await page.goto('/inventory-risk')
  const riskData = page.getByRole('region', { name: 'Inventory risk data' })
  const stocked = riskData.getByRole('row').filter({ has: page.getByRole('button', { name: 'SKU-01', exact: true }) })
  await expect(stocked.getByText('Observed', { exact: true })).toBeVisible()
  await expect(stocked.getByText('Critical', { exact: true })).toBeVisible()
  await expect(stocked.getByText('2025-02-08', { exact: true })).toBeVisible()
  await expect(riskData.getByRole('row').filter({ hasText: 'SKU-02' }).getByRole('cell', { name: 'Stock unavailable', exact: true })).toBeVisible()
  await page.getByLabel('Stock source').selectOption('observed')
  await expect(riskData.getByRole('row').filter({ hasText: 'SKU-02' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Days of supply' }).click()
  await expect(page.getByRole('columnheader', { name: /Days of supply/ })).toHaveAttribute('aria-sort', 'ascending')
  await stocked.getByRole('button', { name: 'SKU-01' }).click()
  await expect(riskData.getByText('Lead-time demand', { exact: true })).toBeVisible()
  await expect(riskData.getByText(/Forecast Studio planning forecast/)).toBeVisible()
  const riskDownload = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Export CSV' }).click()
  const riskPath = await (await riskDownload).path()
  const risks = await readFile(riskPath, 'utf8')
  expect(risks).toContain('"SKU-01","North",40,"observed"')
  expect(risks).not.toContain('SKU-02')

  await page.getByLabel('Supplier lead time (days)').fill('2')
  await page.getByRole('button', { name: 'Assess risk' }).click()
  await expect(stocked.getByText('Buffer unavailable')).toBeVisible()
  await page.getByLabel('Search results').fill('SKU-02')
  await expect(stocked).toHaveCount(0)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)


  await page.goto('/insights')
  await page.getByRole('button', { name: 'Store All stores' }).click()
  await page.getByRole('group', { name: 'Store options' }).getByRole('button', { name: 'North', exact: true }).click()
  await page.getByRole('button', { name: 'Product All products' }).click()
  await page.getByRole('group', { name: 'Product options' }).getByRole('button', { name: 'SKU-01', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Projected stockout risk' })).toBeVisible()

  await page.goto('/replenishment')
  await page.getByLabel('Supplier lead days').fill('7')
  await page.getByLabel('Review period (days)').fill('7')
  await page.getByLabel('Budget (optional)').fill('150')
  await page.getByRole('button', { name: 'Calculate purchase plan' }).click()
  const purchase = page.getByRole('region', { name: 'Purchase plan data' })
  const purchaseRow = purchase.getByRole('row').filter({ has: page.getByRole('button', { name: 'SKU-01', exact: true }) })
  await expect(purchaseRow.getByText('Needs input', { exact: true })).toBeVisible()
  await expect(purchaseRow.getByRole('cell', { name: '40 observed', exact: true })).toBeVisible()
  await expect(page.getByText('Incomplete evidence', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Export purchase plan' })).toBeDisabled()
  await page.reload()
  // Exportable plans must exclude series with unresolved evidence.
  await page.getByRole('textbox', { name: 'Series scope' }).fill('SKU-01 | North')
  await page.getByLabel('Supplier lead days').fill('7')
  await page.getByLabel('Review period (days)').fill('7')
  await page.getByLabel('Budget (optional)').fill('150')
  await page.getByRole('button', { name: 'Calculate purchase plan' }).click()
  await expect(purchaseRow.getByRole('cell', { name: '40 observed', exact: true })).toBeVisible()
  await purchaseRow.getByRole('button', { name: 'SKU-01' }).click()
  await expect(page.getByText('Protection period · 14 days · Automatic safety stock unavailable')).toBeVisible()
  await page.getByLabel('Manual safety stock').fill('5')
  await page.getByLabel('Quoted unit cost').fill('2')
  await page.getByLabel('Pack size').fill('10')
  await page.getByRole('button', { name: 'Apply plan changes' }).click()
  await expect(purchaseRow.getByText('Expedite review', { exact: true })).toBeVisible()
  await expect(purchaseRow.getByText('Partial budget allocation', { exact: true })).toBeVisible()
  await expect(page.getByText('Protection period · 14 days · Manual safety stock')).toBeVisible()
  const quantity = page.getByLabel('Order quantity for SKU-01 at North')
  await expect(quantity).toHaveAttribute('placeholder', '70')
  await quantity.fill('90')
  await page.getByRole('button', { name: 'Apply plan changes' }).click()
  await expect(page.getByText(/Manual quantities exceed the budget/)).toBeVisible()
  await expect(page.getByText('Commitments blocked', { exact: true })).toBeVisible()
  const exportPlan = page.getByRole('button', { name: 'Export purchase plan' })
  await expect(exportPlan).toBeDisabled()
  await quantity.fill('70')
  await page.getByRole('button', { name: 'Apply plan changes' }).click()
  await expect(purchaseRow.getByText('140.00', { exact: true })).toBeVisible()
  await expect(exportPlan).toBeEnabled()
  const purchaseDownload = page.waitForEvent('download')
  await exportPlan.click()
  const purchasePath = await (await purchaseDownload).path()
  const orderCsv = await readFile(purchasePath, 'utf8')
  expect(orderCsv).toContain('"SKU-01","North",40,"observed"')
  expect(orderCsv).toContain(',100,70,70,2,"configured",140,')
  expect(orderCsv).not.toContain('SKU-02')
  expect(orderCsv).toContain('planned_review_unmet_units')
  await expect(page.getByText('Confirmed inbound during review', { exact: true })).toBeVisible()
  await expect(page.getByText('Review unmet demand with planned order', { exact: true })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)

  await quantity.fill('')
  await page.getByLabel('Maximum order').fill('0')
  await page.getByRole('button', { name: 'Apply plan changes' }).click()
  await expect(purchaseRow.getByText('Expedite review', { exact: true })).toBeVisible()
  await expect(purchaseRow.getByText('Supplier restricted', { exact: true })).toBeVisible()
  await expect(exportPlan).toBeDisabled()

  const seriesScope = page.getByRole('textbox', { name: 'Series scope' })
  await seriesScope.fill('  sku-01  |  NORTH  ')
  await expect(purchase).toHaveCount(0)
  await page.getByRole('button', { name: 'Calculate purchase plan' }).click()
  await expect(purchase.getByRole('row')).toHaveCount(2)
  await expect(purchaseRow.getByRole('cell', { name: '40 observed' })).toBeVisible()
  await expect(quantity).toHaveValue('')
  await expect(exportPlan).toBeDisabled()
  await seriesScope.fill('SKU-01 SOUTH')
  await page.getByRole('button', { name: 'Calculate purchase plan' }).click()
  await expect(page.getByRole('heading', { name: 'No series match the current scope.' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Priced order cost' })).toHaveCount(0)

  await seriesScope.fill('SKU-01 North')
  await page.getByLabel('Budget (optional)').fill('')
  await page.getByRole('button', { name: 'Calculate purchase plan' }).click()
  await purchaseRow.getByRole('button', { name: 'SKU-01' }).click()
  await page.getByLabel('Manual safety stock').fill('5')
  await expect(exportPlan).toBeDisabled()
  await page.getByRole('button', { name: 'Apply plan changes' }).click()
  await expect(exportPlan).toBeEnabled()
  let downloads = 0
  page.on('download', () => { downloads += 1 })

  let requests = 0
  let releaseRequest!: () => void
  const held = new Promise<void>(resolve => { releaseRequest = resolve })
  await page.route('**/api/replenishment/export', async route => {
    requests += 1
    await held
    await route.abort()
  })
  try {
    await exportPlan.click()
    const checking = page.getByRole('button', { name: 'Checking evidence…' })
    await expect(checking).toBeDisabled()
    await expect(seriesScope).toBeDisabled()
    await checking.evaluate((button: HTMLButtonElement) => button.click())
  } finally {
    releaseRequest()
  }
  await expect(page.getByRole('alert').filter({ hasText: 'Plan verification is unavailable' })).toBeVisible()
  expect(requests).toBe(1)
  expect(downloads).toBe(0)
  await page.unroute('**/api/replenishment/export')

  const inventory = await request.post('/api/inventory-snapshots', { data: {
    version: draft.version, source: 'manual', rows: [{ product: 'SKU-01', store: 'North', units: 41 }],
  } })
  expect(inventory.ok()).toBeTruthy()
  const snapshot = await inventory.json()
  expect((await request.post('/api/inventory-snapshots/selection', { data: {
    version: draft.version, snapshot_id: snapshot.id, expected_snapshot_id: null, confirmed: true,
  } })).ok()).toBeTruthy()
  await exportPlan.click()
  await expect(page.getByRole('alert').filter({ hasText: 'Active inventory evidence changed' })).toBeVisible()
  await expect(exportPlan).toBeDisabled()
  expect(downloads).toBe(0)
  await page.getByRole('button', { name: 'Recalculate plan' }).click()
  await expect(purchaseRow.getByRole('cell', { name: '41 Manually entered inventory', exact: true })).toBeVisible()
  await expect(exportPlan).toBeEnabled()

  const scope = { version: draft.version, product: 'SKU-01', store: 'North' }
  const forecastChoices = await (await request.post('/api/forecasts/models', { data: scope })).json()
  const naive = forecastChoices.models.find((model: { model: string }) => model.model === 'naive')
  expect((await request.post('/api/forecasts/save', { data: { ...scope, run_id: naive.run_id, model: 'naive', horizon: 7 } })).ok()).toBeTruthy()
  await exportPlan.click()
  await expect(page.getByRole('alert').filter({ hasText: 'Selected model evidence changed' })).toBeVisible()
  await expect(exportPlan).toBeDisabled()
  expect(downloads).toBe(0)
  await page.getByRole('button', { name: 'Recalculate plan' }).click()
  await expect(exportPlan).toBeEnabled()
  await page.route('**/api/replenishment/export', async route => {
    const payload = route.request().postDataJSON()
    // A different signing key and an altered signature both yield the server's unverifiable response.
    payload.evidence.signature = '0'.repeat(64)
    await route.continue({ postData: JSON.stringify(payload) })
  })
  await exportPlan.click()
  await expect(page.getByRole('alert').filter({ hasText: 'The plan receipt cannot be verified' })).toBeVisible()
  await expect(exportPlan).toBeDisabled()
  await expect(page.getByRole('button', { name: 'Recalculate plan' })).toBeEnabled()
  expect(downloads).toBe(0)
  await page.unroute('**/api/replenishment/export')
  await page.getByRole('button', { name: 'Recalculate plan' }).click()
  await expect(exportPlan).toBeEnabled()
})







test('Manual purchase cancellation releases budget and clearing it restores allocation', async ({ page, request }) => {
  const rows = ['date,sku,store,units,inventory,price']
  for (let day = 1; day <= 35; day++) {
    const date = new Date(Date.UTC(2025, 0, day)).toISOString().slice(0, 10)
    rows.push(`${date},PACK-A,North,${8 + day % 7},0,1`, `${date},PACK-B,North,${8 + day % 7},0,1`)
  }
  const uploaded = await request.post('/api/datasets', { data: rows.join('\n'),
    headers: { 'Content-Type': 'text/csv', 'X-Filename': 'pack-allocation.csv' } })
  expect(uploaded.status()).toBe(201)
  const draft = await uploaded.json()
  const validated = await request.post(`/api/datasets/${draft.id}/validate`, { data: { mapping: draft.preview.suggested_mapping } })
  expect(validated.ok()).toBeTruthy()
  expect((await request.post(`/api/datasets/${draft.id}/activate`, {
    data: { report_id: (await validated.json()).report_id, acknowledge_issues: true },
  })).ok()).toBeTruthy()
  for (const product of ['PACK-A', 'PACK-B']) {
    const response = await request.post('/api/models/runs', { data: { version: draft.version, product, store: 'North' } })
    expect(response.status()).toBe(202)
    const id = (await response.json()).id
    await expect.poll(async () => (await (await request.get(`/api/models/runs/${id}`)).json()).status).toBe('completed')
    expect((await request.post(`/api/models/runs/${id}/selection`, { data: { model: 'seasonal_naive' } })).ok()).toBeTruthy()
  }
  await page.goto('/replenishment')
  await page.getByLabel('Supplier lead days').fill('7')
  await page.getByLabel('Review period (days)').fill('7')
  await page.getByLabel('Budget (optional)').fill('25')
  await page.getByRole('checkbox', { name: 'Use observed selling price as a cost proxy' }).check()
  await page.getByRole('button', { name: 'Calculate purchase plan' }).click()
  const apply = page.getByRole('button', { name: 'Apply plan changes' })
  for (const product of ['PACK-A', 'PACK-B']) {
    await page.getByRole('button', { name: product, exact: true }).click()
    await page.getByLabel('Manual safety stock').fill('0')
    await page.getByLabel('Business importance').fill(product === 'PACK-A' ? '5' : '1')
    await apply.click()
    await expect(apply).toBeDisabled()
  }
  const first = page.getByLabel('Order quantity for PACK-A at North')
  const second = page.getByLabel('Order quantity for PACK-B at North')
  const csv = page.getByRole('button', { name: 'Export purchase plan' })
  await expect(first).toHaveAttribute('placeholder', '25')
  await expect(second).toHaveAttribute('placeholder', '0')
  await expect(page.getByText(/Budget compliance is estimated/)).toBeVisible()
  await first.fill('0')
  await expect(csv).toBeDisabled()
  await apply.click()
  await expect(second).toHaveAttribute('placeholder', '25')
  await expect(page.getByText('Automatic allocation changed from 0 to 25')).toBeVisible()
  await expect(first).toHaveValue('0')
  await expect(csv).toBeEnabled()
  await first.fill('')
  await apply.click()
  await expect(first).toHaveAttribute('placeholder', '25')
  await expect(second).toHaveAttribute('placeholder', '0')
})

test('Ambiguous purchase search offers exact choice and drops obsolete responses', async ({ page, request }) => {
  const uploaded = await request.post('/api/datasets', {
    data: 'date,sku,store,units,inventory\n2025-01-01,A B,X,1,10\n2025-01-01,A,B,1,12\n',
    headers: { 'Content-Type': 'text/csv', 'X-Filename': 'literal-scope.csv' },
  })
  expect(uploaded.status()).toBe(201)
  const draft = await uploaded.json()
  const validated = await request.post(`/api/datasets/${draft.id}/validate`, { data: { mapping: draft.preview.suggested_mapping } })
  expect(validated.ok()).toBeTruthy()
  expect((await request.post(`/api/datasets/${draft.id}/activate`, {
    data: { report_id: (await validated.json()).report_id, acknowledge_issues: true },
  })).ok()).toBeTruthy()

  await page.goto('/replenishment')
  await page.getByLabel('Supplier lead days').fill('1')
  await page.getByLabel('Review period (days)').fill('2')
  await page.getByLabel('Series scope').fill('A B')
  const calculate = page.getByRole('button', { name: 'Calculate purchase plan' })
  await calculate.click()
  await expect(page.getByRole('alert')).toContainText('multiple interpretations')
  const choices = page.getByRole('list', { name: 'Exact scope choices' })
  await expect(choices.getByRole('button')).toHaveCount(2)
  await choices.getByRole('button', { name: 'Product “A B”', exact: true }).click()
  await calculate.click()
  const result = page.getByRole('region', { name: 'Purchase plan data' })
  await expect(result.getByRole('cell', { name: '10 observed' })).toBeVisible()

  let release!: () => void
  const hold = new Promise<void>(resolve => { release = resolve })
  let captured!: () => void
  const capture = new Promise<void>(resolve => { captured = resolve })
  await page.route('**/api/replenishment', async route => {
    const payload = route.request().postDataJSON()
    if (payload.selection?.product !== 'A B') return route.continue()
    const response = await route.fetch()
    captured()
    await hold
    await route.fulfill({ response }).catch(() => {})
  })
  await calculate.click()
  await capture
  await page.getByLabel('Scope mode').selectOption('pair')
  await page.getByLabel('Exact product ID').fill('A')
  await page.getByLabel('Exact store ID').fill('B')
  await expect(result).toHaveCount(0)
  await calculate.click()
  await expect(result.getByRole('cell', { name: '12 observed' })).toBeVisible()
  release()
  await page.unrouteAll({ behavior: 'wait' })
  await expect(result.getByRole('cell', { name: '12 observed' })).toBeVisible()
  await expect(result.getByRole('cell', { name: '10 observed' })).toHaveCount(0)
})

test('Insights ties business findings and signed model contributions to an uploaded series', async ({ page, request }) => {
  const csv = ['date,sku,units,store']
  for (let i = 0; i < 56; i++) {
    const day = new Date(Date.UTC(2025, 0, i + 1)).toISOString().slice(0, 10)
    csv.push(`${day},INS-01,${i < 28 ? 4 : 8},North`)
  }
  const uploaded = await request.post('/api/datasets', { data: csv.join('\n'),
    headers: { 'Content-Type': 'text/csv', 'X-Filename': 'insight-series.csv' } })
  expect(uploaded.status()).toBe(201)
  const draft = await uploaded.json()
  const validated = await request.post(`/api/datasets/${draft.id}/validate`, { data: { mapping: draft.preview.suggested_mapping } })
  expect(validated.ok()).toBeTruthy()
  const reviewed = await validated.json()
  const activated = await request.post(`/api/datasets/${draft.id}/activate`, {
    data: { report_id: reviewed.report_id, acknowledge_issues: true },
  })
  expect(activated.ok()).toBeTruthy()
  const training = await request.post('/api/models/runs', {
    data: { version: draft.version, product: 'INS-01', store: 'North' },
  })
  expect(training.status()).toBe(202)
  const run = await training.json()
  await expect.poll(async () => (await (await request.get(`/api/models/runs/${run.id}`)).json()).status).toBe('completed')

  await page.setViewportSize({ width: 390, height: 840 })
  await page.goto('/insights')
  const business = page.getByRole('article').filter({ has: page.getByRole('heading', { name: 'Increasing demand' }) })
  await expect(business.getByText('Observed daily units rose by 100.0% versus the previous 28-calendar-day window.')).toBeVisible()
  await business.getByText('Evidence, rule, and limitations').click()
  await expect(business.getByText('Previous units per day')).toBeVisible()
  await expect(business.getByText(/No cause is established/)).toBeVisible()
  const executive = page.getByRole('region', { name: 'Executive recommendations' })
  await executive.getByRole('button', { name: 'Evaluate recommendations' }).click()
  await expect(executive.getByRole('heading', { name: 'Inventory decision needs current evidence' })).toBeVisible()
  await executive.getByRole('combobox', { name: 'Recommendation topic' }).selectOption('shortage')
  await expect(executive.getByText('No recommendations match these filters.')).toBeVisible()

  const classification = page.getByRole('region', { name: 'ABC–XYZ inventory classification' })
  await classification.getByRole('combobox', { name: 'ABC value basis' }).selectOption('purchase_cost')
  await expect(classification.getByText(/1 with missing value evidence/)).toBeVisible()
  await classification.getByRole('button', { name: 'INS-01', exact: true }).click()
  await classification.getByRole('spinbutton', { name: 'Purchase unit cost' }).fill('2')
  await classification.getByRole('button', { name: 'Apply cost' }).click()
  await expect(classification.getByText(/Total 672/)).toBeVisible()
  await classification.getByText('Financial intelligence', { exact: true }).click()
  await classification.getByRole('combobox', { name: 'Estimate currency' }).selectOption('USD')
  await classification.getByRole('button', { name: 'Review financial evidence' }).click()
  const finance = classification.getByRole('region', { name: 'Financial metrics' })
  await expect(finance.getByRole('row', { name: /^Estimated cost of goods sold/ })).toContainText('672.00 USD')
  await expect(finance.getByRole('row').filter({ has: page.getByRole('rowheader', { name: 'Estimated gross margin', exact: true }) })).toContainText('Unavailable')

  await classification.getByText('Supplier quote comparison', { exact: true }).click()
  await classification.getByRole('combobox', { name: 'Currency code' }).selectOption('USD')
  await classification.getByRole('spinbutton', { name: 'Requested units' }).fill('12')
  for (const [name, supplier, cost] of [['Quote 1', 'North Supply', '2.15'], ['Quote 2', 'West Supply', '3']]) {
    const quote = classification.getByRole('group', { name })
    await quote.getByRole('textbox', { name: 'Supplier name' }).fill(supplier)
    await quote.getByRole('spinbutton', { name: 'Quoted unit cost' }).fill(cost)
  }
  await classification.getByRole('button', { name: 'Compare quotes' }).click()
  await expect(classification.getByText(/Lowest comparable quote: North Supply/)).toBeVisible()
  await expect(classification.getByRole('region', { name: 'Supplier quote results' }).getByText('25.80')).toBeVisible()

  await classification.getByRole('region', { name: 'ABC–XYZ matrix' }).getByRole('button', { name: /100/ }).click()
  await expect(classification.getByText('AX series', { exact: true })).toBeVisible()
  await expect(classification.getByRole('figure', { name: 'Category contribution chart' })).toBeVisible()
  for (const width of [1440, 390, 320]) {
    await page.setViewportSize({ width, height: 840 })
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
  }
  await page.getByText('Open dead-stock and overstock review', { exact: true }).click()
  const stockReview = page.getByRole('region', { name: 'Dead stock and overstock' })
  await expect(stockReview.getByText('Stock unavailable', { exact: false })).toBeVisible()
  await stockReview.getByRole('button', { name: 'INS-01', exact: true }).click()
  await expect(stockReview.getByRole('region', { name: 'Stock review evidence' }).getByText(/Purchase cost.*per unit, entered quote/)).toBeVisible()


  await page.getByRole('button', { name: 'Store All stores' }).click()
  await page.getByRole('group', { name: 'Store options' }).getByRole('button', { name: 'North', exact: true }).click()
  await page.getByRole('button', { name: 'Product All products' }).click()
  await page.getByRole('group', { name: 'Product options' }).getByRole('button', { name: 'INS-01', exact: true }).click()
  await page.getByRole('combobox', { name: 'Model to explain' }).selectOption(run.id + ':ridge')
  const local = page.getByRole('region', { name: 'Next-day prediction explained' })
  await expect(local.getByText('Linear contribution', { exact: true })).toBeVisible()
  await expect(local.getByText(/Target 2025-02-26 · Cutoff 2025-02-25/)).toBeVisible()
  await expect(page.getByRole('region', { name: 'Local feature contributions' })).toBeVisible()
  await expect(page.getByRole('region', { name: 'Global feature importance data' })).toBeVisible()
  await page.getByText('Inspect holdout data').click()
  await expect(page.getByRole('region', { name: 'Holdout evidence' }).getByRole('row')).toHaveCount(12)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)

  await page.getByRole('combobox', { name: 'Model to explain' }).selectOption(run.id + ':naive')
  await expect(local.getByText('Deterministic baseline', { exact: true })).toBeVisible()
  await expect(page.getByText(/no learned feature ranking/)).toBeVisible()
})



test('Scenario Planner compares assumptions and preserves named snapshots across reloads', async ({ page, request }) => {
  const rows = ['date,sku,store,units,inventory,price']
  for (let day = 0; day < 35; day++) {
    rows.push(`${new Date(Date.UTC(2025, 0, day + 1)).toISOString().slice(0, 10)},SCN-01,North,${10 + day % 7},40,6`)
  }
  const upload = await request.post('/api/datasets', { data: rows.join('\n'),
    headers: { 'Content-Type': 'text/csv', 'X-Filename': 'scenario-evidence.csv' } })
  expect(upload.status()).toBe(201)
  const draft = await upload.json()
  const validation = await request.post(`/api/datasets/${draft.id}/validate`, { data: { mapping: draft.preview.suggested_mapping } })
  expect(validation.ok()).toBeTruthy()
  const reviewed = await validation.json()
  const activation = await request.post(`/api/datasets/${draft.id}/activate`, {
    data: { report_id: reviewed.report_id, acknowledge_issues: true },
  })
  expect(activation.ok()).toBeTruthy()
  const training = await request.post('/api/models/runs', { data: { version: draft.version, product: 'SCN-01', store: 'North' } })
  expect(training.status()).toBe(202)
  const run = await training.json()
  await expect.poll(async () => (await (await request.get(`/api/models/runs/${run.id}`)).json()).status).toBe('completed')

  await page.setViewportSize({ width: 390, height: 840 })
  await page.goto('/scenario-planner')
  await page.getByLabel('Baseline lead days').fill('7')
  await page.getByLabel('Baseline review days').fill('7')
  await page.getByLabel('Baseline safety stock policy').selectOption('manual')
  await page.getByLabel('Baseline manual safety units').fill('5')
  await page.getByRole('button', { name: 'Copy baseline policy to modified' }).click()
  await page.getByLabel('Quoted unit cost (optional)').fill('2')
  await page.getByLabel('Estimate revenue using observed selling prices').check()
  await page.getByLabel('Demand adjustment (%)').fill('20')
  await page.getByLabel('Selling-price discount (%)').fill('10')
  await page.getByText('Joint cost and service optimization', { exact: true }).click()
  await page.getByLabel('Compare joint purchase and transfer optimization').check()
  await page.getByLabel('Joint unit-fill target (%)').fill('90')
  await page.getByRole('button', { name: 'Run comparison' }).click()
  await expect(page.getByRole('region', { name: 'Joint cost and service comparison' })).toContainText('insufficient evidence')

  const current = page.getByRole('region', { name: 'Baseline versus modified' })
  await expect(current.getByRole('region', { name: 'Projected outcome comparison' })).toBeVisible()
  for (const width of [1440, 390, 320]) {
    await page.setViewportSize({ width, height: 840 })
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
  }
  await page.setViewportSize({ width: 390, height: 840 })
  await expect(current.getByRole('region', { name: 'Daily scenario stock and unmet demand chart' })).toBeVisible()
  await page.getByText('Inspect series inputs and outcomes', { exact: true }).click()
  await page.getByRole('button', { name: 'SCN-01', exact: true }).click()
  await page.getByText('Baseline daily projection', { exact: true }).click()
  await expect(page.getByRole('region', { name: 'Baseline daily inventory' }).getByRole('row')).toHaveCount(31)
  const demandRow = current.getByRole('row', { name: /Forecast demand/ })
  await expect(demandRow.getByRole('cell', { name: '385', exact: true })).toBeVisible()
  await expect(demandRow.getByRole('cell', { name: '+77', exact: true })).toBeVisible()
  await page.getByLabel('Scenario name').fill('Demand lift')
  await page.getByRole('button', { name: 'Save scenario' }).click()
  await expect(page.getByRole('button', { name: 'Open Demand lift' })).toBeVisible()
  await page.getByLabel('Demand adjustment (%)').fill('-10')
  await page.getByLabel('Modified budget').fill('0')
  await page.getByRole('button', { name: 'Run comparison' }).click()
  await expect(page.getByRole('row', { name: /Planned order/ }).getByRole('cell', { name: '-96' })).toBeVisible()
  await page.getByLabel('Scenario name').fill('Budget freeze')
  await page.getByRole('button', { name: 'Save scenario' }).click()
  await expect(page.getByRole('button', { name: 'Open Budget freeze' })).toBeVisible()

  await page.reload()
  await page.getByRole('button', { name: 'Open Demand lift' }).click()
  await expect(page.getByRole('heading', { name: 'Demand lift', exact: true })).toBeVisible()
  const saved = page.getByRole('region', { name: 'Saved scenarios' })
  await saved.getByLabel('Saved comparison baseline').selectOption({ label: `Demand lift · v${draft.version}` })
  await saved.getByLabel('Saved comparison modified').selectOption({ label: `Budget freeze · v${draft.version}` })
  await saved.getByRole('button', { name: 'Compare saved' }).click()
  await expect(saved.getByRole('heading', { name: 'Saved scenario comparison' })).toBeVisible()
  await expect(saved.getByRole('row', { name: /Forecast demand/ }).getByRole('cell', { name: '-115.5' })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
})

test('reviews, activates, replaces and resets separate inventory without changing sales', async ({ page, request }) => {
  const response = await request.post('/api/datasets', {
    data: 'date,sku,store,units\n2025-02-04,Apples,North,4\n2025-02-04,Tea,South,6\n',
    headers: { 'Content-Type': 'text/csv', 'X-Filename': 'inventory-workflow-sales.csv' },
  })
  expect(response.ok()).toBeTruthy()
  const sales = await response.json()
  const checked = await request.post(`/api/datasets/${sales.id}/validate`, { data: { mapping: sales.preview.suggested_mapping } })
  const report = await checked.json()
  expect((await request.post(`/api/datasets/${sales.id}/activate`, {
    data: { report_id: report.report_id, acknowledge_issues: true },
  })).ok()).toBeTruthy()

  await page.goto('/data-center#inventory-snapshots')
  const workspace = page.getByRole('region', { name: 'Inventory snapshots' })
  await workspace.getByLabel('Inventory CSV', { exact: true }).setInputFiles({
    name: 'counts.csv', mimeType: 'text/csv', buffer: Buffer.from('sku,store,shelf_count,inventory_date\nApples,North,42,2025-02-04\n'),
  })
  await expect(workspace.getByRole('region', { name: 'Inventory CSV preview' })).toBeVisible()
  await expect(workspace.getByLabel('Inventory Product ID')).toHaveValue('sku')
  await workspace.getByLabel('Inventory On-hand stock').selectOption('shelf_count')
  await workspace.getByRole('button', { name: 'Validate and save inventory draft' }).click()
  await expect(workspace.getByRole('region', { name: 'Validated inventory preview' }).getByText('42')).toBeVisible()
  expect((await (await request.get('/api/inventory-snapshots')).json()).active).toBeNull()
  await workspace.getByRole('button', { name: 'Activate inventory', exact: true }).click()
  const confirm = workspace.getByRole('button', { name: 'Confirm inventory change' })
  await confirm.click()
  await expect(workspace.getByRole('status').filter({ hasText: 'Inventory snapshot activated.' })).toBeVisible()
  await page.goto('/inventory-risk')
  await expect(page.getByRole('region', { name: 'Assessment assumptions' }).getByText('Uploaded inventory', { exact: true })).toBeVisible()
  const apples = page.getByRole('region', { name: 'Inventory risk data' }).getByRole('row').filter({ hasText: 'Apples' })
  await expect(apples.getByRole('cell', { name: /42 (Uploaded inventory|Older observation)/ })).toBeVisible()

  await page.goto('/data-center#inventory-snapshots')
  await workspace.getByLabel('Inventory input method').selectOption('manual')
  await workspace.getByLabel('Inventory product and store').selectOption({ label: 'Apples · North' })
  await workspace.getByRole('button', { name: 'Add inventory row' }).click()
  await workspace.getByLabel('On-hand units', { exact: true }).fill('18')
  await workspace.getByRole('button', { name: 'Validate and save inventory draft' }).click()
  await expect(workspace.getByRole('heading', { name: 'Inventory review · Manually entered inventory' })).toBeVisible()
  await workspace.getByRole('button', { name: 'Replace active inventory' }).click()
  await confirm.click()
  await expect(workspace.getByRole('status').filter({ hasText: 'Inventory snapshot activated.' })).toBeVisible()
  await page.goto('/replenishment')
  await page.getByLabel('Supplier lead days').fill('7')
  await page.getByLabel('Review period (days)').fill('7')
  await page.getByRole('button', { name: 'Calculate purchase plan' }).click()
  await expect(page.getByRole('region', { name: 'Purchase plan data' }).getByRole('cell', { name: /18 (Manually entered inventory|Older observation)/ })).toBeVisible()

  await page.goto('/data-center#inventory-snapshots')
  await workspace.getByLabel('Inventory input method').selectOption('simulated')
  await workspace.getByRole('button', { name: 'Generate demo draft' }).click()
  await expect(workspace.getByRole('heading', { name: 'Inventory review · DEMO/SIMULATED inventory' })).toBeVisible()
  await workspace.getByRole('button', { name: 'Replace active inventory' }).click()
  await confirm.click()
  await expect(workspace.getByRole('status').filter({ hasText: 'Inventory snapshot activated.' })).toBeVisible()
  await page.goto('/inventory-risk')
  await expect(page.getByText(/Synthetic stock for demonstration only/)).toBeVisible()
  await page.reload()
  await expect(apples.getByText('DEMO/SIMULATED', { exact: true })).toBeVisible()
  await page.goto('/data-center#inventory-snapshots')
  await page.setViewportSize({ width: 320, height: 840 })
  await workspace.getByText('Saved inventory history', { exact: true }).click()
  await expect(workspace.getByRole('button', { name: /DEMO\/SIMULATED inventory.*Active/ })).toBeVisible()
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  await workspace.getByRole('button', { name: 'Reset active inventory' }).click()
  await confirm.click()
  await expect(workspace.getByRole('status').filter({ hasText: 'Inventory reset.' })).toBeVisible()
  expect((await (await request.get('/api/datasets')).json()).active.id).toBe(sales.id)
})
