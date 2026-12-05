import { Boxes, Moon, Sun } from 'lucide-react'
import { createContext, useContext, useEffect, useState, type ReactNode } from 'react'
import { savePreferences, usePreferences } from './ui/preferences'

type Status = { authenticated: boolean; configured: boolean; demo: boolean; expires_at: string | null }
const Session = createContext({ demo: false, signOut: async () => {}, signingOut: false, signOutError: '' })
export const useSession = () => useContext(Session)

export function SessionGate({ children }: { children: ReactNode }) {
  const preferences = usePreferences()
  const [status, setStatus] = useState<Status | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [check, setCheck] = useState(0)

  useEffect(() => {
    if (busy) return
    const controller = new AbortController()
    async function refresh() {
      try {
        const response = await fetch('/api/auth/session', { cache: 'no-store', signal: controller.signal })
        if (!response.ok) throw new Error()
        const next: Status = await response.json()
        if (!controller.signal.aborted) setStatus(next)
      } catch {
        if (!controller.signal.aborted) {
          setStatus(null)
          setError('The workspace session could not be verified.')
        }
      }
    }
    if (!status) void refresh()
    const expiry = status?.expires_at
    const timer = expiry ? window.setTimeout(() => {
      setStatus(null)
      setError('Your session expired. Sign in again.')
    }, Math.max(0, Date.parse(expiry) - Date.now())) : undefined
    const focus = () => { if (status?.authenticated && !status.demo) void refresh() }
    window.addEventListener('focus', focus)
    return () => {
      controller.abort()
      window.clearTimeout(timer)
      window.removeEventListener('focus', focus)
    }
  }, [busy, check, status?.authenticated, status?.demo, status?.expires_at])

  async function act(action: 'login' | 'logout') {
    setBusy(true)
    setError('')
    try {
      const response = await fetch(`/api/auth/${action}`, { method: 'POST' })
      if (!response.ok) throw new Error()
      if (action === 'logout') {
        setStatus({ authenticated: false, configured: true, demo: false, expires_at: null })
      } else {
        setStatus(await response.json())
      }
    } catch {
      setError(action === 'login' ? 'Sign in through your workspace gateway and try again.' : 'Sign-out failed. Try again.')
    } finally {
      setBusy(false)
    }
  }

  if (status?.authenticated) return <Session.Provider value={{
    demo: status.demo, signOut: () => act('logout'), signingOut: busy, signOutError: error,
  }}>{children}</Session.Provider>

  return <main className="session-screen">
    <section className="panel session-panel" aria-labelledby="session-title">
      <div className="session-heading">
        <Boxes size={24} aria-hidden />
        <button type="button" className="icon-button" aria-label={preferences.theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
          onClick={() => savePreferences({ ...preferences, theme: preferences.theme === 'dark' ? 'light' : 'dark' })}>
          {preferences.theme === 'dark' ? <Sun size={18} /> : <Moon size={18} />}
        </button>
      </div>
      <h1 id="session-title">StockWise Intelligence</h1>
      <p>{status?.configured ? 'Sign in to your workspace with your trusted gateway.' :
        status ? 'Workspace authentication is unavailable. Contact your administrator.' :
          error || 'Checking your workspace session…'}</p>
      {status && error && <p role="alert">{error}</p>}
      {status?.configured && <button type="button" className="button primary" disabled={busy}
        onClick={() => void act('login')}>{busy ? 'Signing in…' : 'Sign in'}</button>}
      {!status && error && <button type="button" className="button" onClick={() => { setError(''); setCheck(value => value + 1) }}>Retry</button>}
    </section>
  </main>
}
