const unavailable = 'Unavailable'
const numberFormat = new Intl.NumberFormat(undefined, { maximumFractionDigits: 6 })
const decimalFormat = new Intl.NumberFormat(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })
const percentFormat = new Intl.NumberFormat(undefined, { style: 'percent', maximumFractionDigits: 1 })
const compactFormat = new Intl.NumberFormat(undefined, { notation: 'compact', maximumFractionDigits: 1 })

export const units = (value: number) => numberFormat.format(value)
export const amount = (value: number) => decimalFormat.format(value)
export const percent = (value: number) => percentFormat.format(value)
export const compact = (value: number) => compactFormat.format(value)
export const formatValue = (value: number | null | undefined, formatter = units) =>
  value == null || !Number.isFinite(value) ? unavailable : formatter(value)

export function formatCurrency(value: number | null | undefined, currency: string | null | undefined) {
  if (value == null || !Number.isFinite(value) || !currency || !/^[A-Z]{3}$/.test(currency)) return unavailable
  const format = new Intl.NumberFormat(undefined, { style: 'currency', currency, currencyDisplay: 'code' })
  const digits = format.formatToParts(value).filter(part => part.type !== 'currency').map(part => part.value).join('').trim()
  return digits + ' ' + currency
}
