"""Investigation orchestrator (Flow Controller equivalent).

Deterministic stage machine per SRD 6.1 / 14:
  collect evidence (parallel-capable agents) -> analyze -> diagnose -> remediate.

Currently runs synchronously inside a background thread per investigation.
The stage boundaries map directly onto a future CrewAI Flow implementation.
"""

import logging
import threading
import traceback
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app import models
from app.agents import analysis, telemetry
from app.agents.investigation_flow import FLOW_AVAILABLE, SentinelOpsFlow
from app.agents.llm_investigator import LLMInvestigator
from app.config import get_settings
from app.db import SessionLocal
from app.schemas import RCAOutput
from app.services import audit, embeddings, memory

logger = logging.getLogger(__name__)

EVIDENCE_AGENTS = ["log_investigator", "deployment_analyst", "infrastructure_analyst"]

_investigator = None
_investigator_checked = False


def _get_investigator() -> LLMInvestigator | None:
    """Lazy singleton; None when crewai/LLM unavailable or misconfigured."""
    global _investigator, _investigator_checked
    if not _investigator_checked:
        try:
            candidate = LLMInvestigator()
            _investigator = candidate if candidate.available() else None
        except Exception:
            logger.exception("LLM investigator init failed; using deterministic analysis")
            _investigator = None
        _investigator_checked = True
    return _investigator


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _incident_dict(incident: models.Incident) -> dict:
    return {
        "id": incident.id,
        "title": incident.title,
        "description": incident.description,
        "severity": incident.severity.value,
        "affected_service": incident.affected_service,
        "error_category": incident.error_category,
        "started_at": incident.started_at.isoformat() if incident.started_at else None,
    }


def _run_agent(db: Session, inv: models.Investigation, agent_name: str, fn) -> tuple[models.AgentExecution, object]:
    """Execute one agent stage with status tracking (FR-06, FR-15)."""
    execution = models.AgentExecution(
        investigation_id=inv.id,
        agent_name=agent_name,
        status=models.AgentExecutionStatus.RUNNING,
        input_reference=f"incident:{inv.incident_id}",
        started_at=_now(),
    )
    db.add(execution)
    db.flush()
    try:
        result = fn()
        execution.status = models.AgentExecutionStatus.COMPLETED
        execution.output_reference = f"agent_execution:{execution.id}"
        execution.completed_at = _now()
        return execution, result
    except Exception as exc:  # noqa: BLE001 - record and isolate failures
        execution.status = models.AgentExecutionStatus.FAILED
        execution.error_message = f"{exc}\n{traceback.format_exc(limit=3)}"
        execution.completed_at = _now()
        logger.exception("agent %s failed for investigation %s", agent_name, inv.id)
        return execution, None


def _evidence_row(incident_id: str, investigation_id: str, item: dict) -> models.Evidence:
    return models.Evidence(
        incident_id=incident_id,
        investigation_id=investigation_id,
        source_type=item["source_type"],
        service_name=item["service_name"],
        description=item["description"],
        observed_at=item.get("observed_at"),
        severity=item.get("severity", "info"),
        reference=item.get("reference"),
        metadata_json=item.get("metadata", {}),
    )


def _run_flow_pipeline(db: Session, inv: models.Investigation,
                       incident: models.Incident, inc_dict: dict,
                       evidence_dicts: list[dict], llm_inv,
                       similar_incidents: list[dict] | None = None) -> None:
    """Run the CrewAI Flow and persist its outputs (hypotheses, remediation)."""
    investigation_id = inv.id
    exec_ids: dict[str, str] = {}

    def tracked(agent_name: str, fn):
        # each agent execution gets its own session -> safe under the flow's
        # parallel ThreadPoolExecutor domain stage
        s = SessionLocal()
        try:
            inv_s = s.get(models.Investigation, investigation_id)
            execution, result = _run_agent(s, inv_s, agent_name, fn)
            try:
                s.commit()
            except Exception:
                s.rollback()
                s.commit()  # one retry after releasing any stale transaction
            if execution is not None:
                exec_ids[agent_name] = execution.id
            return result
        finally:
            s.close()

    def collect_fn(incident_dict: dict):
        return telemetry.collect_evidence(incident_dict)

    def persist_fn(raw_items: list[dict]):
        out = []
        for item in raw_items:
            ev = _evidence_row(incident.id, inv.id, item)
            db.add(ev)
            db.flush()
            out.append({
                "id": ev.id, "source_type": ev.source_type,
                "service_name": ev.service_name, "description": ev.description,
                "severity": ev.severity, "metadata": ev.metadata_json or {},
            })
        db.commit()
        return out

    flow = SentinelOpsFlow()
    flow.configure(
        incident=inc_dict,
        investigation_id=inv.id,
        evidence=evidence_dicts,
        investigator=llm_inv,
        tracked=tracked,
        collect_fn=collect_fn,
        persist_fn=persist_fn,
        similar_incidents=similar_incidents,
        max_cycles=get_settings().max_investigation_cycles,
    )
    flow.kickoff()
    state = flow.state

    # link evidence to the agent execution that owns its source type
    owner = {src: agent for agent, srcs in analysis.AGENT_SOURCE_MAP.items() for src in srcs}
    for e in db.query(models.Evidence).filter(models.Evidence.investigation_id == inv.id):
        agent = owner.get(e.source_type)
        if agent and agent in exec_ids:
            e.agent_execution_id = exec_ids[agent]
    db.commit()

    inv.iteration_count = state.iteration
    if state.errors:
        inv.limitations = (inv.limitations or "") + " Flow errors: " + "; ".join(state.errors)

    rca = RCAOutput.model_validate(state.rca) if state.rca else None
    for h in (rca.hypotheses if rca else []):
        db.add(models.RootCauseHypothesis(
            investigation_id=inv.id,
            description=h["description"],
            confidence_score=h.get("confidence", 0.0),
            status=models.HypothesisStatus.CONFIRMED if h.get("confidence", 0) >= 0.7
            else models.HypothesisStatus.PROPOSED,
            supporting_evidence=h.get("supporting_evidence", []),
            contradicting_evidence=h.get("contradicting_evidence", []),
            missing_information=h.get("missing_information") or None,
            recommended_validation=h.get("recommended_validation"),
        ))
    inv.diagnosis = rca.diagnosis if rca else "Analysis failed."
    inv.limitations = (rca.limitations if rca else "Root cause analysis did not complete.")

    if rca and rca.needs_more_evidence and state.iteration >= state.max_cycles:
        inv.status = models.InvestigationStatus.COMPLETED
        inv.current_stage = "diagnosed"
        inv.completed_at = _now()
        incident.status = models.IncidentStatus.DIAGNOSED
    elif rca:
        inv.status = models.InvestigationStatus.COMPLETED
        inv.current_stage = "diagnosed"
        inv.completed_at = _now()
        incident.status = models.IncidentStatus.DIAGNOSED
    else:
        inv.status = models.InvestigationStatus.FAILED
        inv.current_stage = "failed"
        inv.completed_at = _now()
        incident.status = models.IncidentStatus.FAILED

    if state.remediation:
        rem = state.remediation
        inv.current_stage = "remediation"
        incident.status = models.IncidentStatus.REMEDIATION_PENDING
        db.add(models.RemediationProposal(
            investigation_id=inv.id,
            title=rem["title"],
            description=rem.get("description", ""),
            risk_level=rem.get("risk_level", "medium"),
            technical_explanation=rem.get("technical_explanation"),
            expected_impact=rem.get("expected_impact"),
            prerequisites=rem.get("prerequisites"),
            verification_steps=rem.get("verification_steps"),
            rollback_plan=rem.get("rollback_plan"),
        ))
    db.commit()


def run_investigation(investigation_id: str) -> None:
    """Entry point executed in a background thread."""
    db = SessionLocal()
    try:
        inv = db.get(models.Investigation, investigation_id)
        if inv is None:
            logger.error("investigation %s not found", investigation_id)
            return
        incident = inv.incident
        if incident is None:
            inv.status = models.InvestigationStatus.FAILED
            db.commit()
            return

        inv.status = models.InvestigationStatus.RUNNING
        inv.current_stage = "evidence_collection"
        inv.started_at = _now()
        inv.iteration_count = 1
        incident.status = models.IncidentStatus.INVESTIGATING
        audit.record(db, "investigation.started", resource_type="investigation", resource_id=inv.id,
                     metadata={"incident_id": incident.id})
        db.commit()

        inc_dict = _incident_dict(incident)

        # --- Stage 1: evidence collection (agents run sequentially here; the
        # stage functions are independent and can be parallelized later) ---
        raw_items = telemetry.collect_evidence(inc_dict)
        persisted: list[models.Evidence] = []
        for item in raw_items:
            ev = models.Evidence(
                incident_id=incident.id,
                investigation_id=inv.id,
                source_type=item["source_type"],
                service_name=item["service_name"],
                description=item["description"],
                observed_at=item.get("observed_at"),
                severity=item.get("severity", "info"),
                reference=item.get("reference"),
                metadata_json=item.get("metadata", {}),
            )
            db.add(ev)
            persisted.append(ev)
        db.flush()

        evidence_dicts = [
            {"id": e.id, "source_type": e.source_type, "service_name": e.service_name,
             "description": e.description, "severity": e.severity,
             "metadata": e.metadata_json or {}}
            for e in persisted
        ]
        findings = analysis.build_agent_findings(inc_dict, evidence_dicts)
        llm_inv = _get_investigator()
        similar = memory.find_similar_incidents(db, incident)
        db.commit()  # release the write lock before the flow's parallel agent sessions

        if FLOW_AVAILABLE:
            _run_flow_pipeline(db, inv, incident, inc_dict, evidence_dicts, llm_inv,
                               similar_incidents=similar)
            embeddings.embed_incident(db, incident)
            audit.record(db, "investigation.completed", resource_type="investigation",
                         resource_id=inv.id, metadata={"status": inv.status.value, "flow": True})
            db.commit()
            return

        for agent_name in EVIDENCE_AGENTS:
            def _stage(name=agent_name):
                if llm_inv is not None:
                    try:
                        return llm_inv.analyze_domain(name, inc_dict, evidence_dicts)
                    except Exception:
                        logger.exception("LLM analysis failed for %s; deterministic fallback", name)
                return findings[name]
            execution, result = _run_agent(db, inv, agent_name, _stage)
            finding = result if result is not None else findings[agent_name]
            if hasattr(finding, "evidence_ids"):
                findings[agent_name] = finding
            owned_ids = set(getattr(finding, "evidence_ids", []))
            for e in persisted:
                if e.id in owned_ids:
                    e.agent_execution_id = execution.id
            db.commit()

        # --- Stage 2: root cause analysis ---
        inv.current_stage = "root_cause_analysis"
        incident.status = models.IncidentStatus.ANALYZING
        db.commit()

        def _rca_stage():
            if llm_inv is not None:
                try:
                    return llm_inv.analyze_rca(inc_dict, findings, evidence_dicts,
                                               similar=similar)
                except Exception:
                    logger.exception("LLM RCA failed; deterministic fallback")
            return analysis.analyze_root_causes(inc_dict, evidence_dicts, findings)

        rca_execution, rca = _run_agent(db, inv, "root_cause_analyst", _rca_stage)
        db.commit()

        for h in (rca.hypotheses if rca else []):
            db.add(models.RootCauseHypothesis(
                investigation_id=inv.id,
                description=h["description"],
                confidence_score=h.get("confidence", 0.0),
                status=models.HypothesisStatus.CONFIRMED if h.get("confidence", 0) >= 0.7 else models.HypothesisStatus.PROPOSED,
                supporting_evidence=h.get("supporting_evidence", []),
                contradicting_evidence=h.get("contradicting_evidence", []),
                missing_information=h.get("missing_information") or None,
                recommended_validation=h.get("recommended_validation"),
            ))
        inv.diagnosis = rca.diagnosis if rca else "Analysis failed."
        inv.limitations = rca.limitations if rca else "Root cause analysis did not complete."

        if rca and rca.needs_more_evidence and inv.iteration_count < 3:
            inv.status = models.InvestigationStatus.RUNNING
            inv.current_stage = "needs_more_evidence"
            incident.status = models.IncidentStatus.NEEDS_MORE_EVIDENCE
        else:
            inv.status = models.InvestigationStatus.COMPLETED
            inv.current_stage = "diagnosed"
            inv.completed_at = _now()
            incident.status = models.IncidentStatus.DIAGNOSED

        db.commit()

        # --- Stage 3: remediation proposal ---
        if rca:
            inv.current_stage = "remediation"
            incident.status = models.IncidentStatus.REMEDIATION_PENDING
            db.commit()
            def _rem_stage():
                if llm_inv is not None:
                    try:
                        draft = llm_inv.propose_remediation(inc_dict, rca)
                        return draft.model_dump()
                    except Exception:
                        logger.exception("LLM remediation failed; deterministic fallback")
                return analysis.generate_remediation(rca)

            _, rem_data = _run_agent(db, inv, "remediation_agent", _rem_stage)
            if rem_data:
                db.add(models.RemediationProposal(
                    investigation_id=inv.id,
                    title=rem_data["title"],
                    description=rem_data["description"],
                    risk_level=rem_data.get("risk_level", "medium"),
                    technical_explanation=rem_data.get("technical_explanation"),
                    expected_impact=rem_data.get("expected_impact"),
                    prerequisites=rem_data.get("prerequisites"),
                    verification_steps=rem_data.get("verification_steps"),
                    rollback_plan=rem_data.get("rollback_plan"),
                ))
            db.commit()

        embeddings.embed_incident(db, incident)
        audit.record(db, "investigation.completed", resource_type="investigation",
                     resource_id=inv.id, metadata={"status": inv.status.value})
        db.commit()
    except Exception:
        logger.exception("investigation %s crashed", investigation_id)
        try:
            inv = db.get(models.Investigation, investigation_id)
            if inv:
                inv.status = models.InvestigationStatus.FAILED
                inv.current_stage = "failed"
                inv.completed_at = _now()
                if inv.incident:
                    inv.incident.status = models.IncidentStatus.FAILED
                audit.record(db, "investigation.failed", resource_type="investigation",
                             resource_id=inv.id)
                db.commit()
        except Exception:
            logger.exception("failed to mark investigation %s as failed", investigation_id)
    finally:
        db.close()


def start_investigation_background(investigation_id: str) -> threading.Thread:
    thread = threading.Thread(target=run_investigation, args=(investigation_id,), daemon=True,
                              name=f"investigation-{investigation_id[:8]}")
    thread.start()
    return thread
