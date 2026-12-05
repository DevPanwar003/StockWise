import { useEffect, useState } from 'react'
import { useSession } from './SessionGate'
import { TableRegion } from './ui/TableRegion'
import { formatTimestamp } from './ui/format'

const roles = ['owner', 'manager', 'analyst', 'viewer'] as const
type Member = { subject: string; role: typeof roles[number]; enabled: boolean }
type Event = { actor: string; action: string; created_at: string; request_id: string }

async function access<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch('/api/security/' + path, init)
  const data = await response.json()
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Workspace access could not be updated.')
  return data
}

export function WorkspaceAccess() {
  const { recheck } = useSession()
  const [members, setMembers] = useState<Member[] | null>(null)
  const [selected, setSelected] = useState<Member | null>(null)
  const [events, setEvents] = useState<Event[] | null>(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const message = (error: unknown) => error instanceof Error ? error.message : 'Workspace access is unavailable.'

  useEffect(() => {
    let current = true
    void access<{ memberships: Member[] }>('memberships').then(
      value => { if (current) setMembers(value.memberships) },
      error => { if (current) setError(message(error)) },
    )
    return () => { current = false }
  }, [])

  async function save() {
    if (!selected) return
    setBusy(true); setError(''); setNotice('')
    try {
      const updated = await access<Member>('memberships', {
        method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(selected),
      })
      setMembers(rows => rows?.map(row => row.subject === updated.subject ? updated : row) ?? [])
      setSelected(null)
      setNotice('Workspace membership updated. If access changed, the member must sign in again.')
      recheck()
    } catch (error) {
      setError(message(error))
    } finally {
      setBusy(false)
    }
  }

  async function loadAudit() {
    setBusy(true); setError('')
    try { setEvents((await access<{ events: Event[] }>('audit')).events) }
    catch (error) { setError(message(error)) }
    finally { setBusy(false) }
  }

  return <section className="panel settings-panel" aria-labelledby="workspace-access">
    <h2 id="workspace-access">Workspace access</h2>
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {!members && !error && <p role="status">Loading memberships…</p>}
    {members?.length === 0 && <p>No memberships found.</p>}
    {members && members.length > 0 && <TableRegion className="da-table" label="Workspace memberships">
      <table><thead><tr><th>Member</th><th>Role</th><th>Access</th><th>Action</th></tr></thead>
        <tbody>{members.map(row => <tr key={row.subject}><td>{row.subject}</td><td>{row.role}</td>
          <td>{row.enabled ? 'Enabled' : 'Revoked'}</td><td><button type="button" className="da-text-button" disabled={busy}
            onClick={() => { setSelected(row); setNotice('') }}>Edit <span className="sr-only">{row.subject}</span></button></td></tr>)}</tbody>
      </table>
    </TableRegion>}
    {selected && <form className="cc-filters" onSubmit={event => { event.preventDefault(); void save() }}>
      <p>Editing {selected.subject}</p>
      <label>Workspace role<select value={selected.role} onChange={event => setSelected({ ...selected, role: event.target.value as Member['role'] })}>
        {roles.map(role => <option key={role} value={role}>{role}</option>)}
      </select></label>
      <label><input type="checkbox" checked={selected.enabled} onChange={event => setSelected({ ...selected, enabled: event.target.checked })} /> Enable access</label>
      <button className="button" disabled={busy}>Save membership</button>
      <button type="button" className="button" disabled={busy} onClick={() => setSelected(null)}>Cancel</button>
    </form>}
    <h3>Access audit</h3>
    <p>Recent authenticated requests for exports, planning changes and privileged actions. Entries record the attempt.</p>
    <button type="button" className="button" disabled={busy} onClick={() => void loadAudit()}>{events ? 'Refresh audit' : 'Show audit'}</button>
    {events?.length === 0 && <p>No audit entries found.</p>}
    {events && events.length > 0 && <TableRegion className="da-table" label="Access audit">
      <table><thead><tr><th>Time</th><th>Actor</th><th>Action</th><th>Request ID</th></tr></thead>
      <tbody>{events.map((row, index) => <tr key={row.request_id + index}><td>{formatTimestamp(row.created_at)}</td>
        <td>{row.actor}</td><td>{row.action}</td><td>{row.request_id}</td></tr>)}</tbody></table>
    </TableRegion>}
  </section>
}
