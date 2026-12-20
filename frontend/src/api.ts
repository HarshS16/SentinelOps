import type {
  Evidence, Incident, IncidentList, Investigation, InvestigationDetail,
  Remediation, SimilarIncident, TimelineEvent,
} from './types'

const BASE = '/api/v1'

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...init,
  })
  if (!res.ok) {
    const body = await res.text()
    throw new Error(`${res.status}: ${body}`)
  }
  return res.json() as Promise<T>
}

export const api = {
  listIncidents: (params: Record<string, string> = {}) => {
    const qs = new URLSearchParams(params).toString()
    return req<IncidentList>(`/incidents${qs ? `?${qs}` : ''}`)
  },
  getIncident: (id: string) => req<Incident>(`/incidents/${id}`),
  createIncident: (payload: Partial<Incident>) =>
    req<Incident>('/incidents', { method: 'POST', body: JSON.stringify(payload) }),
  getSimilar: (id: string) => req<SimilarIncident[]>(`/incidents/${id}/similar`),

  listInvestigations: (incidentId: string) =>
    req<Investigation[]>(`/incidents/${incidentId}/investigations`),
  startInvestigation: (incidentId: string) =>
    req<Investigation>(`/incidents/${incidentId}/investigations`, { method: 'POST' }),
  getInvestigation: (id: string) => req<InvestigationDetail>(`/investigations/${id}`),
  getEvidence: (id: string) => req<Evidence[]>(`/investigations/${id}/evidence`),
  getTimeline: (id: string) =>
    req<{ investigation_id: string; events: TimelineEvent[] }>(`/investigations/${id}/timeline`),

  approveRemediation: (id: string, userId: string, comments?: string) =>
    req<Remediation>(`/remediations/${id}/approve`, {
      method: 'POST',
      body: JSON.stringify({ user_id: userId, comments }),
    }),
  rejectRemediation: (id: string, userId: string, comments?: string) =>
    req<Remediation>(`/remediations/${id}/reject`, {
      method: 'POST',
      body: JSON.stringify({ user_id: userId, comments }),
    }),
}
