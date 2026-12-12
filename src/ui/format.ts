import { displayPreferences } from './preferences'

const unavailable = 'Unavailable'
const numberFormats = new Map<string, Intl.NumberFormat>()
const dateFormats = new Map<string, Intl.DateTimeFormat>()

const locale = () => {
  const value = displayPreferences().locale
  return value === 'browser' ? undefined : value
}

function numberLocale() {
  const style = displayPreferences().numberStyle
  return style === 'indian' ? 'en-IN' : style === 'international' ? 'en-US' : locale()
}

function numberFormat(options: Intl.NumberFormatOptions) {
  const language = numberLocale()
  const key = JSON.stringify([language, options])
  let formatter = numberFormats.get(key)
  if (!formatter) {
    formatter = new Intl.NumberFormat(language, options)
    numberFormats.set(key, formatter)
  }
  return formatter
}

function dateFormat(options: Intl.DateTimeFormatOptions, language = locale()) {
  const key = JSON.stringify([language, options])
  let formatter = dateFormats.get(key)
  if (!formatter) {
    formatter = new Intl.DateTimeFormat(language, options)
    dateFormats.set(key, formatter)
  }
  return formatter
}

export const number = (value: number, maximumFractionDigits = 6) => numberFormat({ maximumFractionDigits }).format(value)
export const units = (value: number) => number(value)
export const summaryUnits = (value: number) => number(value, 2)
export const amount = (value: number) => numberFormat({ minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(value)
export const percent = (value: number) => numberFormat({ style: 'percent', maximumFractionDigits: 1 }).format(value)
export const compact = (value: number) => numberFormat({ notation: 'compact', maximumFractionDigits: 1 }).format(value)
export const formatValue = (value: number | null | undefined, formatter = units) =>
  value == null || !Number.isFinite(value) ? unavailable : formatter(value)

export function formatCurrency(value: number | null | undefined, currency: string | null | undefined) {
  if (value == null || !Number.isFinite(value) || !currency || !/^[A-Z]{3}$/.test(currency)) return unavailable
  const { minimumFractionDigits, maximumFractionDigits } = numberFormat({ style: 'currency', currency }).resolvedOptions()
  const digits = numberFormat({ minimumFractionDigits, maximumFractionDigits }).format(value === 0 ? 0 : value)
  return digits + ' ' + currency
}

export function calendarDay(value: string) {
  const date = new Date(value + 'T00:00:00Z')
  if (!Number.isFinite(date.getTime())) return unavailable
  const style = displayPreferences().dateStyle
  if (style === 'iso') return value
  return dateFormat({ month: style, day: 'numeric', year: 'numeric', timeZone: 'UTC' }).format(date)
}

export const calendarMonth = (month: number) =>
  dateFormat({ month: 'short', timeZone: 'UTC' }).format(new Date(Date.UTC(2020, month - 1, 1)))

export function formatTimestamp(value: string | null | undefined, dateOnly = false) {
  if (!value) return unavailable
  const date = new Date(value)
  if (!Number.isFinite(date.getTime())) return unavailable
  const { dateStyle, timeZone: zone } = displayPreferences()
  const timeZone = zone === 'local' ? undefined : zone
  const options: Intl.DateTimeFormatOptions = dateOnly ? {} : {
    hour: 'numeric', minute: '2-digit', second: '2-digit', timeZoneName: 'short',
  }
  if (dateStyle === 'iso') {
    const parts = Object.fromEntries(dateFormat({
      year: 'numeric', month: '2-digit', day: '2-digit', timeZone, ...options, hourCycle: 'h23',
    }, 'en-GB').formatToParts(date).map(part => [part.type, part.value]))
    const day = `${parts.year}-${parts.month}-${parts.day}`
    return dateOnly ? day : `${day} ${parts.hour.padStart(2, '0')}:${parts.minute}:${parts.second} ${parts.timeZoneName}`
  }
  return dateFormat({ year: 'numeric', month: dateStyle, day: 'numeric', timeZone, ...options }).format(date)
}
