export interface Incident {
  id: string
  title: string
  description: string
  severity: 'low' | 'medium' | 'high' | 'critical'
  status: string
  source: string
  affected_service: string
  error_category: string | null
  alert_metadata: Record<string, unknown>
  started_at: string
  created_at: string
  resolved_at: string | null
}

export interface IncidentList {
  items: Incident[]
  total: number
  page: number
  page_size: number
}

export interface AgentExecution {
  id: string
  agent_name: string
  status: string
  input_reference: string | null
  output_reference: string | null
  error_message: string | null
  started_at: string | null
  completed_at: string | null
  created_at: string
}

export interface Hypothesis {
  id: string
  investigation_id: string
  description: string
  confidence_score: number
  status: string
  supporting_evidence: unknown[]
  contradicting_evidence: unknown[]
  missing_information: string | null
  recommended_validation: string | null
  created_at: string
}

export interface Remediation {
  id: string
  investigation_id: string
  title: string
  description: string
  risk_level: string
  status: string
  technical_explanation: string | null
  expected_impact: string | null
  prerequisites: string | null
  verification_steps: string | null
  rollback_plan: string | null
  created_at: string
}

export interface Investigation {
  id: string
  incident_id: string
  status: string
  current_stage: string
  iteration_count: number
  diagnosis: string | null
  limitations: string | null
  started_at: string | null
  completed_at: string | null
  created_at: string
}

export interface InvestigationDetail extends Investigation {
  agent_executions: AgentExecution[]
  hypotheses: Hypothesis[]
  remediations: Remediation[]
}

export interface Evidence {
  id: string
  incident_id: string
  investigation_id: string | null
  agent_execution_id: string | null
  source_type: string
  service_name: string
  description: string
  observed_at: string | null
  severity: string
  reference: string | null
  metadata_json: Record<string, unknown>
  created_at: string
}

export interface TimelineEvent {
  at: string
  stage: string
  detail: string
}

export interface SimilarIncident {
  incident_id: string
  title: string
  severity: string
  status: string
  affected_service: string
  error_category: string | null
  created_at: string
  score: number
  match_reasons: string[]
  investigation_id: string | null
  diagnosis: string | null
  top_hypothesis: string | null
  hypothesis_confidence: number | null
  remediation_title: string | null
  remediation_status: string | null
}
