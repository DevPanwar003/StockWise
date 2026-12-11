import { useEffect, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { listVersions, type Version } from './data-center/api'
import { useSession } from './SessionGate'
import { BusinessOnboarding } from './BusinessOnboarding'
import { SubscriptionPanel } from './SubscriptionPanel'
import { SystemOperations } from './SystemOperations'
import { WorkspaceAccess } from './WorkspaceAccess'
import { useReadOnly } from './capabilities'
import { calendarDay, formatCurrency, formatTimestamp, formatValue, units } from './ui/format'
import { releaseVersion, savePreferences, usePreferences, type Preferences } from './ui/preferences'
import { EvidenceState } from './ui/PageState'
import './settings.css'

export default function Settings() {
  const current = usePreferences()
  const readOnly = useReadOnly()
  const { role, can } = useSession()
  const [draft, setDraft] = useState(current)
  const [dataset, setDataset] = useState<Version | null | undefined>()
  const [error, setError] = useState('')
  const [revision, refresh] = useState(0)
  const [notice, setNotice] = useState('')
  const [temporary, setTemporary] = useState(false)
  useEffect(() => setDraft(value => ({ ...value, theme: current.theme })), [current.theme])
  useEffect(() => {
    const controller = new AbortController()
    setDataset(undefined); setError('')
    void listVersions(0, controller.signal).then(result => {
      if (!controller.signal.aborted) setDataset(result.active)
    }).catch(cause => {
      if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : 'Dataset information could not load.')
    })
    return () => controller.abort()
  }, [revision])

  function change<K extends keyof Preferences>(key: K, value: Preferences[K]) {
    setDraft(previous => ({ ...previous, [key]: value }))
    setNotice('')
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const persisted = savePreferences(draft)
    setDraft({ ...draft, workspace: draft.workspace.trim() || 'Retail workspace' })
    setTemporary(!persisted)
    setNotice(persisted ? 'Display preferences saved.' : 'Preferences applied for this session. Browser storage is unavailable.')
  }

  return <div className="settings-page">
    <header className="overview-head"><div><h1>Settings</h1><p>Manage local display preferences and find workspace configuration.</p></div></header>
    <div className="settings-grid">
      <section className="panel settings-panel" aria-labelledby="display-settings">
        <h2 id="display-settings">Display preferences</h2>
        <form onSubmit={submit} className="settings-form">
          <label>Workspace display name<input value={draft.workspace} maxLength={60}
            onChange={event => change('workspace', event.target.value)} placeholder="Retail workspace" /></label>
          <label><span id="settings-theme">Theme</span><select aria-labelledby="settings-theme" value={draft.theme} onChange={event => change('theme', event.target.value as Preferences['theme'])}>
            <option value="dark">Dark</option><option value="light">Light</option></select></label>
          <label><span id="settings-display-locale">Display locale</span><select aria-labelledby="settings-display-locale" value={draft.locale} onChange={event => change('locale', event.target.value as Preferences['locale'])}>
            <option value="browser">Browser default</option><option value="en-US">English (United States)</option>
            <option value="en-GB">English (United Kingdom)</option><option value="en-IN">English (India)</option></select></label>
          <label><span id="settings-date-format">Date format</span><select aria-labelledby="settings-date-format" value={draft.dateStyle} onChange={event => change('dateStyle', event.target.value as Preferences['dateStyle'])}>
            <option value="short">Abbreviated month</option><option value="long">Full month</option><option value="iso">ISO date (YYYY-MM-DD)</option></select></label>
          <label><span id="settings-number-grouping">Number grouping</span><select aria-labelledby="settings-number-grouping" value={draft.numberStyle} onChange={event => change('numberStyle', event.target.value as Preferences['numberStyle'])}>
            <option value="locale">Match display locale</option><option value="international">International (1,234,567)</option>
            <option value="indian">Indian (12,34,567)</option></select></label>
          <label><span id="settings-display-timezone">Display timezone</span><select aria-labelledby="settings-display-timezone" value={draft.timeZone} onChange={event => change('timeZone', event.target.value as Preferences['timeZone'])}>
            <option value="local">Browser timezone</option><option value="UTC">UTC</option><option value="Asia/Kolkata">Asia/Kolkata</option>
            <option value="Europe/London">Europe/London</option><option value="America/New_York">America/New_York</option></select></label>
          <button className="button" type="submit">Save display preferences</button>
        </form>
        {notice && (temporary ? <EvidenceState kind="error">{notice}</EvidenceState> : <p className="evidence-state" role="status">{notice}</p>)}
      </section>
      <section className="panel settings-panel" aria-labelledby="workspace-info">
        <h2 id="workspace-info">Workspace information</h2>
        <dl className="settings-details">
          {role && <div><dt>Workspace role</dt><dd>{role}</dd></div>}
          <div><dt>Application release</dt><dd>{releaseVersion}</dd></div>
          <div><dt>Active dataset</dt><dd>{dataset ? `v${dataset.version} · ${dataset.filename}` : dataset === null ? 'No active dataset' : error ? 'Unavailable' : 'Loading…'}</dd></div>
          {dataset && <><div><dt>Uploaded rows</dt><dd>{formatValue(dataset.row_count)}</dd></div>
            <div><dt>Activated at</dt><dd>{formatTimestamp(dataset.activated_at)}</dd></div></>}
        </dl>
        {error && <EvidenceState kind="error">{error} <button type="button" onClick={() => refresh(value => value + 1)}>Retry</button></EvidenceState>}
        <Link className="workflow-link" to="/data-center">Open Data Center</Link>
        <h3>Saved format preview</h3>
        <p>Illustrative values</p>
        <dl className="settings-details" aria-label="Format preview">
          <div><dt>Number</dt><dd>{units(1234567.89)}</dd></div>
          <div><dt>Recorded INR example</dt><dd>{formatCurrency(1234567.89, 'INR')}</dd></div>
          <div><dt>Recorded USD example</dt><dd>{formatCurrency(1234567.89, 'USD')}</dd></div>
          <div><dt>Calendar date</dt><dd>{calendarDay('2026-12-04')}</dd></div>
          <div><dt>Timestamp</dt><dd>{formatTimestamp('2026-12-04T00:00:00Z')}</dd></div>
        </dl>
      </section>
    </div>
    {role && <><BusinessOnboarding /><SubscriptionPanel owner={role === 'owner'} /></>}
    {can('admin') && <><WorkspaceAccess /><SystemOperations /></>}
    <section className="panel settings-panel" aria-labelledby="configuration-links">
      <h2 id="configuration-links">Workflow configuration</h2>
      {readOnly || !can('schedule') ? <p>Monitoring and reporting configuration require schedule permission.</p> :
        <p><Link className="workflow-link" to="/command-center#cc-monitoring">Monitoring schedule</Link>
          {' · '}<Link className="workflow-link" to="/reports#report-schedule">Reporting schedules</Link></p>}
      <p><Link className="workflow-link" to="/replenishment#rp-settings">Replenishment assumptions</Link>
        {' · '}<Link className="workflow-link" to="/inventory-risk#ir-assumptions">Inventory risk assumptions</Link></p>
      <p>Scheduling stays in UTC. Calendar dates keep their recorded day. Display preferences preserve recorded values and currency codes.</p>
      <p>Interface translation, currency conversion, and server-wide preferences are unavailable.</p>
    </section>
  </div>
}
