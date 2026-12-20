import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api'
import type { Incident, IncidentList } from '../types'

const SEVERITIES = ['low', 'medium', 'high', 'critical']
const STATUSES = ['registered', 'investigating', 'analyzing', 'diagnosed',
  'needs_more_evidence', 'remediation_pending', 'approved', 'rejected',
  'resolved', 'failed']

export default function IncidentsPage() {
  const [data, setData] = useState<IncidentList | null>(null)
  const [page, setPage] = useState(1)
  const [severity, setSeverity] = useState('')
  const [status, setStatus] = useState('')
  const [service, setService] = useState('')
  const [showForm, setShowForm] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const [form, setForm] = useState<{
    title: string; description: string;
    severity: Incident['severity']; affected_service: string; error_category: string
  }>({
    title: '', description: '', severity: 'medium',
    affected_service: '', error_category: '',
  })

  const load = useCallback(() => {
    const params: Record<string, string> = { page: String(page), page_size: '20' }
    if (severity) params.severity = severity
    if (status) params.status = status
    if (service) params.service = service
    api.listIncidents(params).then(setData).catch(e => setError(e.message))
  }, [page, severity, status, service])

  useEffect(load, [load])

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      await api.createIncident({
        ...form,
        affected_service: form.affected_service || 'unknown',
        error_category: form.error_category || null,
      })
      setShowForm(false)
      setForm({ title: '', description: '', severity: 'medium', affected_service: '', error_category: '' })
      load()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    }
  }

  const totalPages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1

  return (
    <div>
      <div className="page-head">
        <h1>Incidents</h1>
        <button className="btn primary" onClick={() => setShowForm(!showForm)}>
          {showForm ? 'Cancel' : 'New Incident'}
        </button>
      </div>

      {error && <div className="alert error">{error}</div>}

      {showForm && (
        <form className="card form" onSubmit={submit}>
          <input placeholder="Title *" required value={form.title}
            onChange={e => setForm({ ...form, title: e.target.value })} />
          <textarea placeholder="Description" rows={2} value={form.description}
            onChange={e => setForm({ ...form, description: e.target.value })} />
          <div className="row">
            <select value={form.severity}
              onChange={e => setForm({ ...form, severity: e.target.value as Incident['severity'] })}>
              {SEVERITIES.map(s => <option key={s}>{s}</option>)}
            </select>
            <input placeholder="Affected service" value={form.affected_service}
              onChange={e => setForm({ ...form, affected_service: e.target.value })} />
            <input placeholder="Error category" value={form.error_category}
              onChange={e => setForm({ ...form, error_category: e.target.value })} />
          </div>
          <button className="btn primary" type="submit">Create</button>
        </form>
      )}

      <div className="filters">
        <select value={severity} onChange={e => { setSeverity(e.target.value); setPage(1) }}>
          <option value="">All severities</option>
          {SEVERITIES.map(s => <option key={s}>{s}</option>)}
        </select>
        <select value={status} onChange={e => { setStatus(e.target.value); setPage(1) }}>
          <option value="">All statuses</option>
          {STATUSES.map(s => <option key={s}>{s}</option>)}
        </select>
        <input placeholder="Filter by service" value={service}
          onChange={e => { setService(e.target.value); setPage(1) }} />
      </div>

      <div className="card table-wrap">
        <table>
          <thead>
            <tr>
              <th>Title</th><th>Severity</th><th>Status</th>
              <th>Service</th><th>Category</th><th>Created</th>
            </tr>
          </thead>
          <tbody>
            {(data?.items ?? []).map((inc: Incident) => (
              <tr key={inc.id}>
                <td><Link to={`/incidents/${inc.id}`}>{inc.title}</Link></td>
                <td><span className={`badge sev-${inc.severity}`}>{inc.severity}</span></td>
                <td><span className={`badge st-${inc.status}`}>{inc.status}</span></td>
                <td>{inc.affected_service}</td>
                <td>{inc.error_category ?? '—'}</td>
                <td>{new Date(inc.created_at).toLocaleString()}</td>
              </tr>
            ))}
            {data && data.items.length === 0 && (
              <tr><td colSpan={6} className="muted">No incidents</td></tr>
            )}
          </tbody>
        </table>
      </div>

      <div className="pager">
        <button className="btn" disabled={page <= 1} onClick={() => setPage(p => p - 1)}>Prev</button>
        <span>{page} / {totalPages} ({data?.total ?? 0})</span>
        <button className="btn" disabled={page >= totalPages} onClick={() => setPage(p => p + 1)}>Next</button>
      </div>
    </div>
  )
}
