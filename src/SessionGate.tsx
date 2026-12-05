import { Boxes, Moon, Sun } from 'lucide-react'
import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import { savePreferences, usePreferences } from './ui/preferences'

type Workspace = { id: string; name: string }
type Status = { authenticated: boolean; configured: boolean; demo: boolean; expires_at: string | null; role?: string; permissions?: string[]; tenant_id?: string; workspaces?: Workspace[] }
const Session = createContext({ demo: false, role: '', tenant: '', workspaces: [] as Workspace[], switchWorkspace: async (_id: string) => {}, can: (_permission: string): boolean => false, signOut: async () => {}, recheck: () => {}, signingOut: false, signOutError: '' })
export const useSession = () => useContext(Session)

export function SessionGate({ children }: { children: ReactNode }) {
  const preferences = usePreferences()
  const [status, setStatus] = useState<Status | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [invitation, setInvitation] = useState('')
  const [check, setCheck] = useState(0)
  const lastCheck = useRef(0)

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
    if (!status || check !== lastCheck.current) void refresh()
    lastCheck.current = check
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
  }, [busy, check, status?.authenticated, status?.demo, status?.expires_at, status?.role])

  async function act(action: 'login' | 'logout') {
    setBusy(true)
    setError('')
    try {
      const withInvitation = action === 'login' && invitation.trim().length > 0
      const response = await fetch(`/api/auth/${action}`, {
        method: 'POST',
        ...(withInvitation ? { headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ invitation: invitation.trim() }) } : {}),
      })
      if (!response.ok) throw new Error(withInvitation ? 'The invitation could not be redeemed for this identity.' : '')
      if (action === 'logout') {
        setStatus({ authenticated: false, configured: true, demo: false, expires_at: null })
      } else {
        setStatus(await response.json())
        setInvitation('')
      }
    } catch (error) {
      setError(error instanceof Error && error.message ? error.message : action === 'login'
        ? 'Sign in through your workspace gateway and try again.' : 'Sign-out failed. Try again.')
    } finally {
      setBusy(false)
    }
  }

  async function switchWorkspace(id: string) {
    setBusy(true)
    setError('')
    try {
      const response = await fetch('/api/auth/switch', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ tenant_id: id }),
      })
      if (!response.ok) throw new Error()
      window.location.reload()
    } catch {
      setError('The selected workspace could not be opened.')
      setBusy(false)
    }
  }

  if (status?.authenticated) return <Session.Provider value={{
    demo: status.demo, role: status.role ?? '', tenant: status.tenant_id ?? '',
    workspaces: status.workspaces ?? [], switchWorkspace,
    can: permission => status.demo ? permission !== 'admin' : Boolean(status.permissions?.includes(permission)),
    signOut: () => act('logout'), recheck: () => setCheck(value => value + 1), signingOut: busy, signOutError: error,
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
      {status?.configured && <details>
        <summary>Have an employee invitation?</summary>
        <label>Invitation code<input value={invitation} onChange={event => setInvitation(event.target.value)}
          type="password" autoComplete="off" maxLength={43} /></label>
      </details>}
      {status?.configured && <button type="button" className="button primary" disabled={busy}
        onClick={() => void act('login')}>{busy ? 'Signing in…' : 'Sign in'}</button>}
      {!status && error && <button type="button" className="button" onClick={() => { setError(''); setCheck(value => value + 1) }}>Retry</button>}
    </section>
  </main>
}
