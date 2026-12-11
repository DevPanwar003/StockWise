import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { PilotGuide } from './PilotGuide'
import { useSession } from './SessionGate'
import { formatTimestamp } from './ui/format'

type Progress = {
  business: { name: string; industry: string | null; currency: string | null; timezone: string | null; locale: string | null; region: string | null } | null
  sales_active: boolean
  inventory_configured: boolean
}

export function BusinessOnboarding() {
  const { can } = useSession()
  const [progress, setProgress] = useState<Progress | null>(null)
  const [error, setError] = useState('')
  const [invitation, setInvitation] = useState<{ code: string; expires_at: string } | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    const controller = new AbortController()
    async function load() {
      try {
        const response = await fetch('/api/onboarding', { signal: controller.signal })
        if (!response.ok) throw new Error()
        setProgress(await response.json())
      } catch {
        if (!controller.signal.aborted) setError('Workspace onboarding status is unavailable.')
      }
    }
    void load()
    return () => controller.abort()
  }, [])

  async function invite(form: HTMLFormElement) {
    const values = new FormData(form)
    setError(''); setInvitation(null); setBusy(true)
    try {
      const response = await fetch('/api/onboarding/invitations', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ subject: values.get('subject'), role: values.get('role') }),
      })
      const data = await response.json()
      if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'The invitation could not be issued.')
      setInvitation(data)
      form.reset()
    } catch (error) {
      setError(error instanceof Error ? error.message : 'The invitation could not be issued.')
    } finally { setBusy(false) }
  }

  const business = progress?.business
  return <section className="panel settings-panel" aria-labelledby="business-onboarding">
    <h2 id="business-onboarding">Business onboarding</h2>
    {error && <p role="alert">{error}</p>}
    {!progress && !error && <p role="status">Loading workspace setup…</p>}
    {progress && <>
      <dl className="settings-details">
        <div><dt>Registered business</dt><dd>{business?.name ?? 'Unavailable'}</dd></div>
        <div><dt>Industry</dt><dd>{business?.industry ?? 'Unspecified'}</dd></div>
        <div><dt>Business currency</dt><dd>{business?.currency ?? 'Unspecified'}</dd></div>
        <div><dt>Regional settings</dt><dd>{[business?.region, business?.locale, business?.timezone].filter(Boolean).join(' · ') || 'Unspecified'}</dd></div>
      </dl>
      <ol className="workflow-timeline">
        <li>Sales dataset · {progress.sales_active ? 'Active' : 'Upload, validate and activate sales data.'}</li>
        <li>Inventory · {progress.inventory_configured ? 'Source configured' : 'Map an inventory column or activate an inventory snapshot.'}</li>
      </ol>
      {can('data') && <Link className="workflow-link" to="/data-center">Open sales and inventory imports</Link>}
      <PilotGuide hasProfile={Boolean(business?.currency && business?.timezone && business?.industry)} hasSales={progress.sales_active} canImport={can('data')} canAdmin={can('admin')} />
    </>}
    {can('admin') && <>
      <h3>Invite an employee</h3>
      <p>Enter their exact verified gateway subject. The invitation expires after 24 hours.</p>
      <form className="cc-filters" onSubmit={event => { event.preventDefault(); void invite(event.currentTarget) }}>
        <label>Verified gateway subject<input name="subject" required maxLength={255} /></label>
        <label>Invitation role<select name="role" defaultValue="viewer"><option value="viewer">Viewer</option>
          <option value="analyst">Analyst</option><option value="manager">Manager</option></select></label>
        <button className="button" disabled={busy}>Create invitation</button>
      </form>
      {invitation && <div>
        <label>Single-use invitation code<input value={invitation.code} readOnly onFocus={event => event.currentTarget.select()} /></label>
        <p>Share privately with the invited employee. Expires {formatTimestamp(invitation.expires_at)}.</p>
      </div>}
    </>}
  </section>
}
