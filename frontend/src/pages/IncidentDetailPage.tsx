import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { api } from '../api'
import type {
  Evidence, Incident, Investigation, InvestigationDetail,
  Remediation, SimilarIncident, TimelineEvent,
} from '../types'

type Tab = 'timeline' | 'evidence' | 'hypotheses' | 'remediation' | 'similar'

const ACTIVE = new Set(['pending', 'running', 'analyzing', 'needs_more_evidence'])

export default function IncidentDetailPage() {
  const { id = '' } = useParams()
  const [incident, setIncident] = useState<Incident | null>(null)
  const [investigations, setInvestigations] = useState<Investigation[]>([])
  const [selected, setSelected] = useState<string | null>(null)
  const [detail, setDetail] = useState<InvestigationDetail | null>(null)
  const [evidence, setEvidence] = useState<Evidence[]>([])
  const [timeline, setTimeline] = useState<TimelineEvent[]>([])
  const [similar, setSimilar] = useState<SimilarIncident[]>([])
  const [tab, setTab] = useState<Tab>('timeline')
  const [error, setError] = useState<string | null>(null)
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null)

  const refreshInvestigations = useCallback(async () => {
    const invs = await api.listInvestigations(id)
    setInvestigations(invs)
    setSelected(prev => prev ?? invs[0]?.id ?? null)
    return invs
  }, [id])

  const loadDetail = useCallback(async (invId: string) => {
    const [d, ev, tl] = await Promise.all([
      api.getInvestigation(invId), api.getEvidence(invId), api.getTimeline(invId),
    ])
    setDetail(d); setEvidence(ev); setTimeline(tl.events)
  }, [])

  useEffect(() => {
    api.getIncident(id).then(setIncident).catch(e => setError(e.message))
    api.getSimilar(id).then(setSimilar).catch(() => setSimilar([]))
    refreshInvestigations().catch(e => setError(e.message))
  }, [id, refreshInvestigations])

  useEffect(() => {
    if (!selected) return
    loadDetail(selected).catch(e => setError(e.message))
  }, [selected, loadDetail])

  // poll while any investigation is active
  useEffect(() => {
    const active = investigations.some(i => ACTIVE.has(i.status))
    if (active && !pollRef.current) {
      pollRef.current = setInterval(() => {
        refreshInvestigations().then(invs => {
          const cur = invs.find(i => i.id === selected)
          if (cur) loadDetail(cur.id).catch(() => {})
        }).catch(() => {})
      }, 2000)
    }
    if (!active && pollRef.current) {
      clearInterval(pollRef.current); pollRef.current = null
    }
    return () => { if (pollRef.current) { clearInterval(pollRef.current); pollRef.current = null } }
  }, [investigations, selected, refreshInvestigations, loadDetail])

  const startInvestigation = async () => {
    try {
      const inv = await api.startInvestigation(id)
      setSelected(inv.id)
      refreshInvestigations()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  const decide = async (rem: Remediation, decision: 'approve' | 'reject') => {
    const userId = window.prompt('Approver user id', 'engineer-1') ?? ''
    if (!userId) return
    const comments = window.prompt('Comments (optional)', '') ?? undefined
    try {
      if (decision === 'approve') await api.approveRemediation(rem.id, userId, comments)
      else await api.rejectRemediation(rem.id, userId, comments)
      if (selected) await loadDetail(selected)
      api.getIncident(id).then(setIncident)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  if (!incident) return <div className="card">{error ?? 'Loading…'}</div>

  const sortedHyp = [...(detail?.hypotheses ?? [])]
    .sort((a, b) => b.confidence_score - a.confidence_score)

  return (
    <div>
      <Link to="/" className="muted">← Incidents</Link>
      <div className="page-head">
        <div>
          <h1>{incident.title}</h1>
          <div className="meta">
            <span className={`badge sev-${incident.severity}`}>{incident.severity}</span>
            <span className={`badge st-${incident.status}`}>{incident.status}</span>
            <span>{incident.affected_service}</span>
            {incident.error_category && <span>{incident.error_category}</span>}
          </div>
        </div>
        <button className="btn primary" onClick={startInvestigation}
          disabled={investigations.some(i => ACTIVE.has(i.status))}>
          Start Investigation
        </button>
      </div>
      {incident.description && <p className="muted">{incident.description}</p>}
      {error && <div className="alert error">{error}</div>}

      <div className="layout">
        <aside className="card">
          <h3>Investigations</h3>
          {investigations.length === 0 && <p className="muted">None yet</p>}
          {investigations.map(inv => (
            <button key={inv.id}
              className={`inv-item ${inv.id === selected ? 'active' : ''}`}
              onClick={() => setSelected(inv.id)}>
              <span className={`badge st-${inv.status}`}>{inv.status}</span>
              <small>{new Date(inv.created_at).toLocaleString()}</small>
              <small>iter {inv.iteration_count}</small>
            </button>
          ))}
        </aside>

        <section className="card main">
          {!detail && <p className="muted">Select an investigation</p>}
          {detail && (
            <>
              <div className="inv-head">
                <span className={`badge st-${detail.status}`}>{detail.status}</span>
                <span className="muted">stage: {detail.current_stage}</span>
                {detail.diagnosis && <p className="diagnosis">{detail.diagnosis}</p>}
                {detail.limitations && <p className="muted small">Limitations: {detail.limitations}</p>}
              </div>

              <div className="tabs">
                {(['timeline', 'evidence', 'hypotheses', 'remediation', 'similar'] as Tab[]).map(t => (
                  <button key={t} className={tab === t ? 'active' : ''}
                    onClick={() => setTab(t)}>{t}</button>
                ))}
              </div>

              {tab === 'timeline' && (
                <ul className="timeline">
                  {timeline.map((ev, i) => (
                    <li key={i}>
                      <time>{new Date(ev.at).toLocaleTimeString()}</time>
                      <strong>{ev.stage}</strong>
                      <span>{ev.detail}</span>
                    </li>
                  ))}
                  {timeline.length === 0 && <li className="muted">No events</li>}
                </ul>
              )}

              {tab === 'evidence' && (
                <table>
                  <thead><tr><th>Source</th><th>Service</th><th>Sev</th><th>Description</th></tr></thead>
                  <tbody>
                    {evidence.map(ev => (
                      <tr key={ev.id}>
                        <td>{ev.source_type}</td>
                        <td>{ev.service_name}</td>
                        <td><span className={`badge sev-${ev.severity}`}>{ev.severity}</span></td>
                        <td className="desc">{ev.description}</td>
                      </tr>
                    ))}
                    {evidence.length === 0 && <tr><td colSpan={4} className="muted">No evidence</td></tr>}
                  </tbody>
                </table>
              )}

              {tab === 'hypotheses' && (
                <div>
                  {sortedHyp.map(h => (
                    <div key={h.id} className="hyp">
                      <div className="hyp-head">
                        <span className={`badge st-${h.status}`}>{h.status}</span>
                        <div className="confidence">
                          <div className="bar" style={{ width: `${h.confidence_score * 100}%` }} />
                        </div>
                        <strong>{Math.round(h.confidence_score * 100)}%</strong>
                      </div>
                      <p>{h.description}</p>
                      {h.supporting_evidence.length > 0 && (
                        <details><summary>Supporting evidence ({h.supporting_evidence.length})</summary>
                          <pre>{JSON.stringify(h.supporting_evidence, null, 2)}</pre></details>
                      )}
                      {h.missing_information && <p className="muted small">Missing: {h.missing_information}</p>}
                      {h.recommended_validation && <p className="muted small">Validate: {h.recommended_validation}</p>}
                    </div>
                  ))}
                  {sortedHyp.length === 0 && <p className="muted">No hypotheses</p>}
                </div>
              )}

              {tab === 'remediation' && (
                <div>
                  {detail.remediations.map(rem => (
                    <div key={rem.id} className="rem">
                      <div className="hyp-head">
                        <h3>{rem.title}</h3>
                        <span className={`badge risk-${rem.risk_level}`}>{rem.risk_level} risk</span>
                        <span className={`badge st-${rem.status}`}>{rem.status}</span>
                      </div>
                      <p>{rem.description}</p>
                      {rem.technical_explanation && <><h4>Technical</h4><p>{rem.technical_explanation}</p></>}
                      {rem.expected_impact && <><h4>Expected impact</h4><p>{rem.expected_impact}</p></>}
                      {rem.prerequisites && <><h4>Prerequisites</h4><p>{rem.prerequisites}</p></>}
                      {rem.verification_steps && <><h4>Verification</h4><p>{rem.verification_steps}</p></>}
                      {rem.rollback_plan && <><h4>Rollback</h4><p>{rem.rollback_plan}</p></>}
                      {rem.status === 'proposed' && (
                        <div className="row">
                          <button className="btn primary" onClick={() => decide(rem, 'approve')}>Approve</button>
                          <button className="btn danger" onClick={() => decide(rem, 'reject')}>Reject</button>
                        </div>
                      )}
                    </div>
                  ))}
                  {detail.remediations.length === 0 && <p className="muted">No remediation proposed</p>}
                </div>
              )}

              {tab === 'similar' && (
                <div>
                  {similar.map(s => (
                    <div key={s.incident_id} className="hyp">
                      <div className="hyp-head">
                        <Link to={`/incidents/${s.incident_id}`}>{s.title}</Link>
                        <span className={`badge sev-${s.severity}`}>{s.severity}</span>
                        <strong>score {s.score}</strong>
                      </div>
                      <p className="muted small">{s.match_reasons.join(', ')}</p>
                      {s.diagnosis && <p>{s.diagnosis}</p>}
                      {s.top_hypothesis && <p className="muted small">Top hypothesis: {s.top_hypothesis} ({Math.round((s.hypothesis_confidence ?? 0) * 100)}%)</p>}
                      {s.remediation_title && <p className="muted small">Past remediation: {s.remediation_title} [{s.remediation_status}]</p>}
                    </div>
                  ))}
                  {similar.length === 0 && <p className="muted">No similar historical incidents</p>}
                </div>
              )}
            </>
          )}
        </section>
      </div>
    </div>
  )
}
