import { createContext, useContext, useEffect, useState, type ComponentProps, type ReactNode } from 'react'
import { useSession } from '../SessionGate'

// Matches the currencies with defined minor units in the purchasing API.
export const supportedCurrencies = ['USD', 'EUR', 'GBP', 'INR', 'CAD', 'AUD', 'NZD', 'CHF', 'CNY', 'SGD', 'AED', 'SAR',
  'ZAR', 'BRL', 'MXN', 'SEK', 'NOK', 'DKK', 'HKD', 'JPY', 'KRW', 'KWD', 'BHD', 'OMR', 'JOD', 'TND'].sort()
const WorkspaceCurrency = createContext('')
type Preference = { tenant: string; currency: string }

export function WorkspaceCurrencyProvider({ children }: { children: ReactNode }) {
  const { tenant, demo } = useSession()
  const [preference, setPreference] = useState<Preference | null>(null)
  useEffect(() => {
    if (demo || !tenant) return
    const controller = new AbortController()
    void fetch('/api/onboarding', { signal: controller.signal }).then(response => response.ok ? response.json() : null)
      .then(profile => {
        if (!controller.signal.aborted) setPreference({ tenant, currency: profile?.business?.currency ?? '' })
      }).catch(() => { if (!controller.signal.aborted) setPreference(null) })
    return () => controller.abort()
  }, [demo, tenant])
  return <WorkspaceCurrency.Provider value={!demo && preference?.tenant === tenant ? preference.currency : ''}>
    {children}
  </WorkspaceCurrency.Provider>
}

type Props = Omit<ComponentProps<'select'>, 'value' | 'defaultValue' | 'children'> & {
  value?: string
  defaultValue?: string
  allowed?: readonly string[]
}

export function CurrencySelect({ value, defaultValue, allowed = supportedCurrencies, onChange, ...props }: Props) {
  const preferred = useContext(WorkspaceCurrency)
  const current = value ?? defaultValue ?? ''
  const options = supportedCurrencies.filter(code => allowed.includes(code))
  return <select {...props} value={value} defaultValue={defaultValue ?? (value === undefined ? '' : undefined)} onChange={onChange}>
    <option value="">{props.required ? 'Choose currency' : 'No currency selected'}</option>
    {current && !options.includes(current) && <option value={current}>{current} · existing record</option>}
    {options.map(code => <option key={code} value={code}>{code}{code === preferred ? ' · workspace preference' : ''}</option>)}
  </select>
}
