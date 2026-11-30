import { useCallback, useEffect, useState } from 'react'
import './style.css'
import {
  api,
  ApiError,
  Application,
  getToken,
  Incident,
  Member,
  Service,
  setToken,
} from './api'
import { Field, FormModal, FormSpec, Modal } from './Forms'
import Icon from './Icon'

type Entity = 'incident' | 'service' | 'member' | 'app'
type Dialog =
  | null
  | { kind: 'login' }
  | { kind: 'form'; entity: Entity; item?: Incident | Service | Member | Application }
  | { kind: 'detail'; id: number }
  | { kind: 'confirm'; message: string; run: () => Promise<unknown>; done: string }

const PRIORITIES = ['CRITICAL', 'HIGH', 'MEDIUM', 'LOW']
const STATUSES = ['OPEN', 'INVESTIGATING', 'RESOLVED']
const label = (s: string) => s[0] + s.slice(1).toLowerCase()
const initials = (name: string) =>
  name
    .split(' ')
    .map((x) => x[0])
    .join('')
    .slice(0, 2)
    .toUpperCase()
const hoursAgo = (iso: string) =>
  Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 3600000))
const savedApp = () => {
  try {
    return Number(localStorage.getItem('pulse-app')) || null
  } catch {
    return null
  }
}

export default function App() {
  const [apps, setApps] = useState<Application[]>([])
  const [appId, setAppId] = useState<number | null>(savedApp())
  const [items, setItems] = useState<Incident[]>([])
  const [services, setServices] = useState<Service[]>([])
  const [members, setMembers] = useState<Member[]>([])
  const [loaded, setLoaded] = useState<'loading' | 'ready' | 'error'>('loading')
  const [admin, setAdmin] = useState(!!getToken())
  const [dialog, setDialog] = useState<Dialog>(null)
  const [notice, setNotice] = useState('')
  const [view, setView] = useState('Overview')
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState('All incidents')
  const [priority, setPriority] = useState('All priorities')
  const [period, setPeriod] = useState('7')

  const current = apps.find((a) => a.id === appId) ?? null
  const base = `/apps/${appId}`

  // Reload the application list and everything inside the selected application.
  const refresh = useCallback(async (wanted: number | null = appId) => {
    try {
      const list = await api.get<Application[]>('/apps')
      setApps(list)
      const id = list.find((a) => a.id === wanted)?.id ?? list[0]?.id ?? null
      setAppId(id)
      try {
        if (id) localStorage.setItem('pulse-app', String(id))
      } catch {
        // Remembering the choice is optional.
      }
      if (id) {
        const [i, s, m] = await Promise.all([
          api.get<Incident[]>(`/apps/${id}/incidents`),
          api.get<Service[]>(`/apps/${id}/services`),
          api.get<Member[]>(`/apps/${id}/members`),
        ])
        setItems(i)
        setServices(s)
        setMembers(m)
      } else {
        setItems([])
        setServices([])
        setMembers([])
      }
      setLoaded('ready')
    } catch {
      setLoaded('error')
    }
  }, [appId])

  useEffect(() => {
    refresh()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  useEffect(() => {
    if (notice) {
      const t = setTimeout(() => setNotice(''), 4500)
      return () => clearTimeout(t)
    }
  }, [notice])
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setDialog(null)
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  // Run a change on the server, then reload. A 401 means the login has expired.
  async function run<T>(action: () => Promise<T>, success: string, select?: (result: T) => number) {
    try {
      const result = await action()
      setDialog(null)
      await refresh(select ? select(result) : appId)
      setNotice(success)
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) {
        setToken(null)
        setAdmin(false)
        setDialog({ kind: 'login' })
        setNotice('Please log in again.')
      } else {
        // A rejected delete closes its confirmation; a rejected form stays open to fix.
        setDialog((d) => (d?.kind === 'confirm' ? null : d))
        setNotice(e instanceof Error ? e.message : 'Something went wrong')
      }
    }
  }

  async function login(values: Record<string, string>) {
    try {
      setToken(await api.login(values.password))
      setAdmin(true)
      setDialog(null)
      setNotice('Logged in as admin')
    } catch {
      setNotice('Wrong password')
    }
  }

  function logout() {
    setToken(null)
    setAdmin(false)
    setNotice('Logged out')
  }

  const count = (s: string) => items.filter((i) => i.status === s).length
  const active = items.length - count('RESOLVED')
  const filtered = items.filter(
    (i) =>
      (i.title + ' ' + i.category + ' ' + i.id + ' ' + i.assignee)
        .toLowerCase()
        .includes(query.toLowerCase()) &&
      (status === 'All incidents' || i.status === status) &&
      (priority === 'All priorities' || i.priority === priority),
  )

  function exportCSV() {
    const rows = filtered.map((i) =>
      [i.id, i.title, i.priority, i.status, i.category, i.assignee]
        .map((v) => '"' + String(v).replaceAll('"', '""') + '"')
        .join(','),
    )
    const csv = ['ID,Title,Priority,Status,Service,Assignee', ...rows].join('\n')
    const a = document.createElement('a')
    a.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv' }))
    a.download = 'incidents.csv'
    a.click()
    URL.revokeObjectURL(a.href)
    setNotice('Report exported')
  }

  function showFilter(text: string) {
    setView('Incidents')
    setQuery(text)
    setStatus('All incidents')
    setPriority('All priorities')
  }

  // --- Forms ----------------------------------------------------------------
  const text = (name: string, label: string, required = true, max = 100): Field => ({
    name,
    label,
    required,
    max,
  })

  function specFor(entity: Entity, item?: object): FormSpec {
    const it = item as Record<string, unknown> | undefined
    const v = (k: string) => (it?.[k] == null ? '' : String(it[k]))
    const editing = !!it
    const noun = { incident: 'incident', service: 'service', member: 'team member', app: 'application' }[entity]
    const adding = { incident: 'Create an incident', service: 'Add a service', member: 'Add a team member', app: 'New application' }[entity]
    const head = {
      eyebrow: editing ? 'KEEP IT CURRENT' : 'KEEP YOUR TEAM IN THE LOOP',
      title: editing ? `Edit ${noun}` : adding,
      intro: editing ? 'Changes are saved for everyone.' : `Fill in the details for the new ${noun}.`,
      submit: editing ? 'Save changes' : 'Save',
    }
    if (entity === 'app')
      return { ...head, values: { name: v('name'), environment: v('environment') || 'Production', description: v('description') },
        fields: [text('name', 'Application name'), text('environment', 'Environment'), { ...text('description', 'Description', false, 500), type: 'textarea' }] }
    if (entity === 'service')
      return { ...head, values: { name: v('name'), description: v('description') },
        fields: [text('name', 'Service name'), { ...text('description', 'Description', false, 500), type: 'textarea' }] }
    if (entity === 'member')
      return { ...head, values: { name: v('name'), role: v('role') || 'Responder', email: v('email') },
        fields: [text('name', 'Name'), text('role', 'Role'), text('email', 'Email', false, 200)] }
    return {
      ...head,
      values: { title: v('title'), description: v('description'), priority: v('priority') || 'MEDIUM',
        service_id: v('service_id') || String(services[0]?.id ?? ''), assignee_id: v('assignee_id'), status: v('status') || 'OPEN' },
      fields: [
        text('title', 'Incident title', true, 180),
        { ...text('description', 'Description', true, 4000), type: 'textarea' },
        { name: 'priority', label: 'Priority', type: 'select', options: PRIORITIES.map((p) => [p, label(p)]) },
        { name: 'service_id', label: 'Service', type: 'select', options: services.map((s) => [String(s.id), s.name]) },
        { name: 'assignee_id', label: 'Assign to', type: 'select', options: [['', 'Unassigned'], ...members.map((m): [string, string] => [String(m.id), m.name])] },
        ...(editing ? [{ name: 'status', label: 'Status', type: 'select' as const, options: STATUSES.map((s): [string, string] => [s, label(s)]) }] : []),
      ],
    }
  }

  function save(entity: Entity, item: { id: number } | undefined, values: Record<string, string>) {
    if (entity === 'app') {
      const path = item ? `/apps/${item.id}` : '/apps'
      return run(
        () => (item ? api.patch<Application>(path, values) : api.post<Application>(path, values)),
        item ? 'Application updated' : 'Application created',
        (saved) => saved.id,
      )
    }
    const collection = { incident: 'incidents', service: 'services', member: 'members' }[entity]
    const body: Record<string, unknown> = { ...values }
    if (entity === 'incident') {
      body.service_id = Number(values.service_id)
      body.assignee_id = values.assignee_id ? Number(values.assignee_id) : null
      if (!item) delete body.status
    }
    const path = `${base}/${collection}`
    return run(
      () => (item ? api.patch(`${path}/${item.id}`, body) : api.post(path, body)),
      `${{ incident: 'Incident', service: 'Service', member: 'Team member' }[entity]} ${item ? 'updated' : 'created'}`,
    )
  }

  function askDelete(entity: Entity, item: { id: number; name?: string; title?: string }) {
    const collection = { incident: 'incidents', service: 'services', member: 'members', app: '' }[entity]
    const path = entity === 'app' ? `/apps/${item.id}` : `${base}/${collection}/${item.id}`
    const extra = entity === 'app' ? ' Its services, team and incidents will be deleted too.' : ''
    setDialog({
      kind: 'confirm',
      message: `Delete "${item.name ?? item.title}"?${extra} This cannot be undone.`,
      run: () => api.remove(path),
      done: 'Deleted',
    })
  }

  const openForm = (entity: Entity, item?: Incident | Service | Member | Application) => {
    if (entity === 'incident' && !item && !services.length) {
      setNotice('Add a service first, then create incidents for it.')
      setView('Services')
      return
    }
    setDialog({ kind: 'form', entity, item })
  }

  const selected = dialog?.kind === 'detail' ? items.find((i) => i.id === dialog.id) : undefined
  const heading =
    view === 'Overview' ? 'Overview' : view === 'Incidents' ? 'Incident management' : view === 'Services' ? 'Service directory' : 'Your response team'
  const createFor = view === 'Services' ? 'service' : view === 'Team' ? 'member' : 'incident'
  const createLabel = { incident: 'Create incident', service: 'Add service', member: 'Add team member' }[createFor]

  // --- Page -----------------------------------------------------------------
  return (
    <div className="app">
      <aside>
        <a className="brand" href="#" onClick={() => setView('Overview')}>
          <b><Icon name="pulse" /></b>pulse<span>.</span>
        </a>
        <div className="workspace">
          <b>{initials(current?.name ?? 'P')}</b>
          <div>
            <select aria-label="Application" value={appId ?? ''} onChange={(e) => refresh(Number(e.target.value))}>
              {apps.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
              {!apps.length && <option value="">No applications</option>}
            </select>
            <small>{current?.environment ?? 'Create an application to begin'}</small>
          </div>
        </div>
        {admin && (
          <div className="app-actions">
            <button onClick={() => openForm('app')}>+ New application</button>
            {current && <button onClick={() => openForm('app', current)}>Edit</button>}
            {current && <button className="danger" onClick={() => askDelete('app', current)}>Delete</button>}
          </div>
        )}
        <p className="nav-label">WORKSPACE</p>
        <nav>
          {[['Overview', 'grid'], ['Incidents', 'pulse'], ['Services', 'server'], ['Team', 'users']].map(([name, icon]) => (
            <button key={name} className={view === name ? 'nav active' : 'nav'} onClick={() => setView(name)}>
              <Icon name={icon} /><span>{name}</span>{name === 'Incidents' && <em>{active}</em>}
            </button>
          ))}
        </nav>
        <div className="aside-bottom">
          <div className="profile">
            <b className="avatar coral">{admin ? 'AD' : 'GU'}</b>
            <div>{admin ? 'Administrator' : 'Guest'}<small>{admin ? 'Can edit everything' : 'Read-only access'}</small></div>
            <i />
          </div>
        </div>
      </aside>
      <div className="main-shell">
        <header>
          <div>Workspace <span>/</span> <strong>{view}</strong></div>
          <div className="top-actions">
            {current && <span className="environment"><i />{current.environment}</span>}
            {admin
              ? <button className="secondary" onClick={logout}>Log out</button>
              : <button className="primary" onClick={() => setDialog({ kind: 'login' })}>Admin login</button>}
          </div>
        </header>
        <main>
          <div className="page-heading">
            <div>
              <div className="eyebrow">{current ? current.name.toUpperCase() : 'YOUR OPERATIONS, AT A GLANCE'}</div>
              <h1>{heading}</h1>
              <p>{current?.description || 'A clear picture. A faster response. A more reliable system.'}</p>
            </div>
            {admin && current && (
              <button className="primary" onClick={() => openForm(createFor)}><Icon name="plus" />{createLabel}</button>
            )}
          </div>
          <div className="health">
            <b><Icon name="pulse" /></b>
            <div>
              <strong>{active ? 'Your team is on it.' : 'All systems operational.'}</strong>
              <p>{active} active incidents are being tracked across {services.length} services.</p>
            </div>
            <span><i />{loaded === 'ready' ? 'API connected' : loaded === 'loading' ? 'Connecting…' : 'API unavailable'}</span>
          </div>

          {loaded === 'ready' && !current ? (
            <section className="panel directory">
              <h2>No applications yet</h2>
              <p>{admin ? 'Create the first application to start tracking services, team and incidents.' : 'An administrator needs to create the first application. Use Admin login at the top.'}</p>
              {admin && <button className="primary" onClick={() => openForm('app')}>+ New application</button>}
            </section>
          ) : (
            <>
              <div className="stats">
                {[
                  ['Total incidents', items.length, 'pulse', 'neutral', 'Across all services'],
                  ['Open incidents', count('OPEN'), 'grid', 'orange', 'Awaiting a response'],
                  ['Investigating', count('INVESTIGATING'), 'clock', 'blue', 'Actively being worked on'],
                  ['Resolved', count('RESOLVED'), 'check', 'green', 'Back to business as usual'],
                ].map(([title, n, icon, color, sub]) => (
                  <section className="stat" key={title}>
                    <div className="stat-top">{title}<b className={String(color)}><Icon name={String(icon)} /></b></div>
                    <div className="stat-value">{n}
                      <svg viewBox="0 0 100 32" className={String(color)}><path d="M1 26 13 22 24 25 35 15 46 20 57 10 68 14 79 5 90 10 99 3" /></svg>
                    </div>
                    <small><i className={String(color)} />{sub}</small>
                  </section>
                ))}
              </div>

              {view === 'Overview' && (
                <div className="middle-grid">
                  <Trend period={period} setPeriod={setPeriod} />
                  <section className="panel services">
                    <div className="panel-heading"><div><h2>Service health</h2><p>Your service overview</p></div><Icon name="server" /></div>
                    {services.slice(0, 4).map((s) => (
                      <button className="service-row" key={s.id} onClick={() => showFilter(s.name)}>
                        <span className="service-icon"><Icon name="server" /></span>
                        <strong>{s.name}</strong>
                        <span className={s.active_incidents ? 'degraded' : 'operational'}><i />{s.active_incidents ? 'Degraded' : 'Operational'}</span>
                      </button>
                    ))}
                    {!services.length && <p className="muted pad">No services yet.</p>}
                    <button className="service-link" onClick={() => setView('Services')}>View all services →</button>
                  </section>
                </div>
              )}

              {(view === 'Services' || view === 'Team') && (
                <section className="panel directory">
                  <h2>{view === 'Team' ? 'Response team' : 'Services'}</h2>
                  <div className="directory-grid">
                    {(view === 'Team' ? members : services).map((e, n) => (
                      <div className="directory-card" key={e.id}>
                        <button className="card-main" onClick={() => showFilter(e.name)}>
                          {view === 'Team' ? <span className={'avatar tone-' + (n % 3)}>{initials(e.name)}</span> : <Icon name="server" />}
                          <h3>{e.name}</h3>
                          <p>{'role' in e ? e.role + ' · ' : ''}{e.active_incidents} active incidents</p>
                          <span>View incidents →</span>
                        </button>
                        {admin && (
                          <div className="row-actions">
                            <button onClick={() => openForm(view === 'Team' ? 'member' : 'service', e)}>Edit</button>
                            <button className="danger" onClick={() => askDelete(view === 'Team' ? 'member' : 'service', e)}>Delete</button>
                          </div>
                        )}
                      </div>
                    ))}
                    {!(view === 'Team' ? members : services).length && <p className="muted">Nothing here yet.{admin ? ' Use the button above to add one.' : ''}</p>}
                  </div>
                </section>
              )}

              {(view === 'Overview' || view === 'Incidents') && (
                <section className="panel incidents">
                  <div className="panel-heading">
                    <div><h2>{view === 'Overview' ? 'Recent incidents' : 'All incidents'} <em>{items.length}</em></h2><p>Track, investigate, and resolve in one place.</p></div>
                    <button className="secondary" onClick={exportCSV}>↓ &nbsp;Export</button>
                  </div>
                  <div className="filters">
                    <div className="tabs">
                      {['All incidents', ...STATUSES].map((s) => (
                        <button key={s} className={status === s ? 'selected' : ''} onClick={() => setStatus(s)}>
                          {s === 'All incidents' ? s : label(s)}<span>{s === 'All incidents' ? items.length : count(s)}</span>
                        </button>
                      ))}
                    </div>
                    <div className="filter-inputs">
                      <label className="search"><Icon name="search" /><input aria-label="Search incidents" placeholder="Search incidents..." value={query} onChange={(e) => setQuery(e.target.value)} /></label>
                      <select aria-label="Filter priority" value={priority} onChange={(e) => setPriority(e.target.value)}>
                        <option>All priorities</option>{PRIORITIES.map((s) => <option key={s}>{s}</option>)}
                      </select>
                    </div>
                  </div>
                  <div className="table-scroll">
                    <table>
                      <thead><tr>{['INCIDENT', 'PRIORITY', 'STATUS', 'SERVICE', 'ASSIGNEE', 'CREATED', ''].map((s, n) => <th key={n}>{s}</th>)}</tr></thead>
                      <tbody>
                        {filtered.map((i) => (
                          <tr key={i.id} onClick={() => setDialog({ kind: 'detail', id: i.id })}>
                            <td><button className="incident-title">{i.title}</button><small>INC-{i.id}</small></td>
                            <td><span className={'priority ' + i.priority.toLowerCase()}>▥ &nbsp;{label(i.priority)}</span></td>
                            <td><span className={'status ' + i.status.toLowerCase()}><i />{label(i.status)}</span></td>
                            <td className="muted">{i.category}</td>
                            <td><div className="assignee"><span className="avatar mini tone-0">{initials(i.assignee)}</span>{i.assignee.split(' ')[0]}</div></td>
                            <td className="muted">{hoursAgo(i.created_at)}h ago</td>
                            <td className="muted">›</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                    {!filtered.length && (
                      <div className="empty">
                        <Icon name="search" /><h3>No incidents found</h3><p>Try another search or clear your filters.</p>
                        <button className="secondary" onClick={() => showFilter('')}>Clear filters</button>
                      </div>
                    )}
                  </div>
                  <div className="table-footer">Showing {filtered.length} of {items.length} incidents<span><i />Changes saved to database</span></div>
                </section>
              )}
            </>
          )}
          <footer>Built for uptime. Designed for clarity.<span>Pulse Incident Tracker · {new Date().getFullYear()}</span></footer>
        </main>
      </div>

      {notice && (
        <div className="toast" role="status"><Icon name="check" />{notice}<button aria-label="Dismiss notification" onClick={() => setNotice('')}>×</button></div>
      )}

      {dialog?.kind === 'login' && (
        <FormModal
          spec={{ eyebrow: 'ADMINISTRATOR', title: 'Admin login', intro: 'Log in to create, edit and delete. Viewing needs no login.', submit: 'Log in',
            fields: [{ name: 'password', label: 'Password', type: 'password', required: true }], values: {} }}
          onSubmit={login}
          onClose={() => setDialog(null)}
        />
      )}
      {dialog?.kind === 'form' && (
        <FormModal
          spec={specFor(dialog.entity, dialog.item as never)}
          onSubmit={(values) => save(dialog.entity, dialog.item, values)}
          onClose={() => setDialog(null)}
        />
      )}
      {dialog?.kind === 'confirm' && (
        <Modal onClose={() => setDialog(null)}>
          <h2 id="modal-title">Are you sure?</h2>
          <p>{dialog.message}</p>
          <div className="modal-actions">
            <button className="secondary" onClick={() => setDialog(null)}>Cancel</button>
            <button className="primary danger-fill" onClick={() => run(dialog.run, dialog.done)}>Delete</button>
          </div>
        </Modal>
      )}
      {selected && (
        <Modal onClose={() => setDialog(null)}>
          <div className="eyebrow">INC-{selected.id} · {selected.category}</div>
          <h2 id="modal-title">{selected.title}</h2>
          <div className="detail-badges">
            <span className={'priority ' + selected.priority.toLowerCase()}>{label(selected.priority)}</span>
            <span className={'status ' + selected.status.toLowerCase()}><i />{label(selected.status)}</span>
          </div>
          <p className="description">{selected.description}</p>
          <div className="detail-info">
            <span>Assigned to<strong>{selected.assignee}</strong></span>
            <span>Reported<strong>{new Date(selected.created_at).toLocaleString()}</strong></span>
          </div>
          {admin ? (
            <>
              <label>Update incident status
                <select value={selected.status} onChange={(e) => run(() => api.patch(`${base}/incidents/${selected.id}`, { status: e.target.value }), 'Incident status updated')}>
                  {STATUSES.map((s) => <option key={s} value={s}>{label(s)}</option>)}
                </select>
              </label>
              <div className="modal-actions">
                <button className="secondary danger" onClick={() => askDelete('incident', selected)}>Delete</button>
                <button className="primary" onClick={() => openForm('incident', selected)}>Edit</button>
              </div>
            </>
          ) : (
            <div className="detail-note">Log in as admin to change this incident.</div>
          )}
        </Modal>
      )}
    </div>
  )
}

function Trend({ period, setPeriod }: { period: string; setPeriod: (v: string) => void }) {
  const line = period === '7'
    ? 'M0 114 C50 114 65 50 115 58 S185 120 230 93 S305 15 350 30 S420 115 465 88 S535 40 580 55 S660 110 700 82'
    : 'M0 130 Q70 10 140 60 T280 80 T420 30 T560 65 T700 35'
  const days = period === '7'
    ? ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
    : ['Nov 15', 'Nov 17', 'Nov 19', 'Nov 21', 'Nov 23', 'Nov 25', 'Nov 28']
  return (
    <section className="panel trend">
      <div className="panel-heading">
        <div><h2>Incident activity</h2><p>Understand your team's response over time</p></div>
        <select aria-label="Chart time range" value={period} onChange={(e) => setPeriod(e.target.value)}>
          <option value="7">Last 7 days</option><option value="14">Last 14 days</option>
        </select>
      </div>
      <div className="chart">
        <div className="y-axis">{[12, 9, 6, 3, 0].map((n) => <span key={n}>{n}</span>)}</div>
        <div className="plot">
          {[0, 1, 2, 3, 4].map((n) => <div key={n} className="gridline" style={{ top: n * 25 + '%' }} />)}
          <svg viewBox="0 0 700 160" preserveAspectRatio="none" aria-label="Illustrative incident activity">
            <defs><linearGradient id="area" x1="0" y1="0" x2="0" y2="1"><stop stopColor="#159b8d" stopOpacity=".18" /><stop offset="1" stopColor="#159b8d" stopOpacity="0" /></linearGradient></defs>
            <path d={line + ' V160 H0Z'} fill="url(#area)" />
            <path d={line} fill="none" stroke="#159b8d" strokeWidth="3" />
            <path d="M0 140 Q65 115 115 125 T230 133 T350 100 T465 124 T580 113 T700 130" stroke="#b9c6cd" strokeDasharray="5 5" fill="none" strokeWidth="2" />
          </svg>
          <div className="x-axis">{days.map((s) => <span key={s}>{s}</span>)}</div>
        </div>
      </div>
      <div className="legend"><span><i />Incidents</span><span><i />Resolved</span><small>Illustrative trend · demo data</small></div>
    </section>
  )
}
