/** Fixed illustrative snapshots. All totals and deltas are supplied by the demo fixture. */
export const sales = {
  '7 days': {
    range: 'Jun 24–30, 2025', revenue: '$31,860', units: '804', changes: ['+5.2%', '+3.8%'],
    points: [
      { day: 'Jun 24', current: 3920, prior: 3700 }, { day: 'Jun 25', current: 4160, prior: 4100 },
      { day: 'Jun 26', current: 3720, prior: 3850 }, { day: 'Jun 27', current: 4600, prior: 4200 },
      { day: 'Jun 28', current: 5210, prior: 4800 }, { day: 'Jun 29', current: 4970, prior: 4700 },
      { day: 'Jun 30', current: 5280, prior: 4935 },
    ],
  },
  '30 days': {
    range: 'Jun 1–30, 2025', revenue: '$128,450', units: '3,284', changes: ['+12.4%', '+8.2%'],
    points: [
      { day: 'Jun 1–3', current: 9160, prior: 8500 }, { day: 'Jun 4–6', current: 10700, prior: 8900 },
      { day: 'Jun 7–9', current: 10100, prior: 9300 }, { day: 'Jun 10–12', current: 13600, prior: 10200 },
      { day: 'Jun 13–15', current: 12400, prior: 10900 }, { day: 'Jun 16–18', current: 15550, prior: 11200 },
      { day: 'Jun 19–21', current: 13900, prior: 12400 }, { day: 'Jun 22–24', current: 15100, prior: 13100 },
      { day: 'Jun 25–27', current: 12480, prior: 14200 }, { day: 'Jun 28–30', current: 15460, prior: 15585 },
    ],
  },
}
export type Period = keyof typeof sales
export const periods = ['7 days', '30 days'] as const satisfies readonly Period[]

export const inventory = [
  { label: 'Healthy', count: 173, share: '72.1%', tone: 'good' },
  { label: 'Low stock', count: 18, share: '7.5%', tone: 'warning' },
  { label: 'Overstocked', count: 49, share: '20.4%', tone: 'blue' },
] as const

export const risks = [
  { name: 'Everyday Oat Milk', sku: 'SKU-1042', stock: '2 days of cover', severity: 'High' },
  { name: 'House Blend Coffee', sku: 'SKU-1086', stock: '4 days of cover', severity: 'Elevated' },
  { name: 'Sea Salt Crackers', sku: 'SKU-1124', stock: '5 days of cover', severity: 'Elevated' },
] as const

export const products = [
  { name: 'House Blend Coffee', sku: 'SKU-1086', category: 'Beverages', units: '486', revenue: '$7,776' },
  { name: 'Everyday Oat Milk', sku: 'SKU-1042', category: 'Beverages', units: '392', revenue: '$2,744' },
  { name: 'Sea Salt Crackers', sku: 'SKU-1124', category: 'Pantry', units: '328', revenue: '$1,968' },
  { name: 'Dark Chocolate Bites', sku: 'SKU-1168', category: 'Snacks', units: '274', revenue: '$2,192' },
] as const

export const activity = [
  { title: 'Sample dataset prepared', detail: 'June retail snapshot', date: 'Jun 30, 2025', kind: 'dataset' },
  { title: 'Inventory snapshot recorded', detail: '240 sample SKUs', date: 'Jun 29, 2025', kind: 'inventory' },
  { title: 'Sales snapshot recorded', detail: 'June sample transactions', date: 'Jun 28, 2025', kind: 'sales' },
] as const

