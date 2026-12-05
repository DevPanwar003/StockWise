import { useSyncExternalStore } from 'react'

export const locales = ['browser', 'en-US', 'en-GB', 'en-IN'] as const
export const dateStyles = ['short', 'long', 'iso'] as const
export const numberStyles = ['locale', 'international', 'indian'] as const
export const timeZones = ['local', 'UTC', 'Asia/Kolkata', 'Europe/London', 'America/New_York'] as const
const themes = ['dark', 'light'] as const
const key = 'stockwise-display-preferences'
const label = 'Retail workspace'
export const releaseVersion = 'v0.7.1-rc.1'

export type Preferences = {
  theme: typeof themes[number]
  locale: typeof locales[number]
  dateStyle: typeof dateStyles[number]
  numberStyle: typeof numberStyles[number]
  timeZone: typeof timeZones[number]
  workspace: string
}

function choice<T extends string>(options: readonly T[], value: unknown, fallback: T): T {
  return options.find(option => option === value) ?? fallback
}

function read(): Preferences {
  const defaults: Preferences = { theme: 'dark', locale: 'browser', dateStyle: 'short',
    numberStyle: 'locale', timeZone: 'local', workspace: label }
  try {
    const stored = JSON.parse(localStorage.getItem(key) ?? '{}') as Partial<Preferences> | null
    const name = typeof stored?.workspace === 'string' ? stored.workspace.trim().slice(0, 60) : ''
    return {
      theme: choice(themes, localStorage.getItem('stockwise-theme'), 'dark'),
      locale: choice(locales, stored?.locale, 'browser'),
      dateStyle: choice(dateStyles, stored?.dateStyle, 'short'),
      numberStyle: choice(numberStyles, stored?.numberStyle, 'locale'),
      timeZone: choice(timeZones, stored?.timeZone, 'local'),
      workspace: name || label,
    }
  } catch {
    return { ...defaults, theme: typeof document !== 'undefined' && document.documentElement.dataset.theme === 'light' ? 'light' : 'dark' }
  }
}

let current = read()
const listeners = new Set<() => void>()
const subscribe = (callback: () => void) => {
  listeners.add(callback)
  return () => { listeners.delete(callback) }
}
export const displayPreferences = () => current
export const usePreferences = () => useSyncExternalStore(subscribe, displayPreferences)

export function savePreferences(next: Preferences) {
  current = { ...next, workspace: next.workspace.trim() || label }
  document.documentElement.dataset.theme = current.theme
  listeners.forEach(listener => listener())
  try {
    const { theme, ...display } = current
    localStorage.setItem('stockwise-theme', theme)
    localStorage.setItem(key, JSON.stringify(display))
    return true
  } catch {
    return false
  }
}
