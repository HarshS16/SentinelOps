from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


# ---------- Incidents ----------

class IncidentCreate(BaseModel):
    title: str
    description: str = ""
    severity: Literal["low", "medium", "high", "critical"] = "medium"
    source: str = "manual"
    affected_service: str = "unknown"
    error_category: str | None = None
    alert_metadata: dict[str, Any] = Field(default_factory=dict)
    started_at: datetime | None = None


class IncidentUpdate(BaseModel):
    title: str | None = None
    description: str | None = None
    severity: Literal["low", "medium", "high", "critical"] | None = None
    status: str | None = None
    error_category: str | None = None
    alert_metadata: dict[str, Any] | None = None


class IncidentOut(BaseModel):
    id: str
    title: str
    description: str
    severity: str
    status: str
    source: str
    affected_service: str
    error_category: str | None
    alert_metadata: dict[str, Any]
    started_at: datetime
    created_at: datetime
    resolved_at: datetime | None

    model_config = {"from_attributes": True}


class IncidentListOut(BaseModel):
    items: list[IncidentOut]
    total: int
    page: int
    page_size: int


# ---------- Investigations ----------

class InvestigationOut(BaseModel):
    id: str
    incident_id: str
    status: str
    current_stage: str
    iteration_count: int
    diagnosis: str | None
    limitations: str | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime

    model_config = {"from_attributes": True}


class AgentExecutionOut(BaseModel):
    id: str
    agent_name: str
    status: str
    input_reference: str | None
    output_reference: str | None
    error_message: str | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime

    model_config = {"from_attributes": True}


class EvidenceOut(BaseModel):
    id: str
    incident_id: str
    investigation_id: str | None
    agent_execution_id: str | None
    source_type: str
    service_name: str
    description: str
    observed_at: datetime | None
    severity: str
    reference: str | None
    metadata_json: dict[str, Any]
    created_at: datetime

    model_config = {"from_attributes": True}


class HypothesisOut(BaseModel):
    id: str
    investigation_id: str
    description: str
    confidence_score: float
    status: str
    supporting_evidence: list[Any]
    contradicting_evidence: list[Any]
    missing_information: str | None
    recommended_validation: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


class RemediationOut(BaseModel):
    id: str
    investigation_id: str
    title: str
    description: str
    risk_level: str
    status: str
    technical_explanation: str | None
    expected_impact: str | None
    prerequisites: str | None
    verification_steps: str | None
    rollback_plan: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


class InvestigationDetailOut(InvestigationOut):
    agent_executions: list[AgentExecutionOut] = []
    hypotheses: list[HypothesisOut] = []
    remediations: list[RemediationOut] = []


# ---------- Approvals ----------

class ApprovalCreate(BaseModel):
    user_id: str = "anonymous"
    comments: str | None = None


class ApprovalOut(BaseModel):
    id: str
    remediation_id: str
    user_id: str
    decision: str
    comments: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


class SimilarIncidentOut(BaseModel):
    """A historically similar incident surfaced by investigation memory (FR-13).

    Supporting context only — never proof of shared root cause."""

    incident_id: str
    title: str
    severity: str
    status: str
    affected_service: str
    error_category: str | None
    created_at: str
    score: int
    vector_similarity: float = 0.0
    match_reasons: list[str]
    investigation_id: str | None
    diagnosis: str | None
    top_hypothesis: str | None
    hypothesis_confidence: float | None
    remediation_title: str | None
    remediation_status: str | None


# ---------- Webhooks ----------

class AlertWebhook(BaseModel):
    title: str
    description: str = ""
    severity: str = "medium"
    affected_service: str = "unknown"
    error_category: str | None = None
    source: str = "webhook"
    alert_metadata: dict[str, Any] = Field(default_factory=dict)
    started_at: datetime | None = None
    dedup_key: str | None = None


# ---------- Agent structured outputs ----------

class AgentFinding(BaseModel):
    """Structured output contract for evidence-collection agents."""

    summary: str
    errors_found: list[str] = Field(default_factory=list)
    affected_services: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    potential_causes: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)


class RCAOutput(BaseModel):
    """Structured output contract for the Root Cause Analyst."""

    hypotheses: list[dict[str, Any]] = Field(default_factory=list)
    diagnosis: str = ""
    confidence: float = 0.0
    needs_more_evidence: bool = False
    missing_information: str = ""
    limitations: str = ""


class RemediationDraft(BaseModel):
    """Structured output contract for the Remediation Agent."""

    title: str
    description: str = ""
    risk_level: Literal["low", "medium", "high"] = "medium"
    technical_explanation: str = ""
    expected_impact: str = ""
    prerequisites: str = ""
    verification_steps: str = ""
    rollback_plan: str = ""
