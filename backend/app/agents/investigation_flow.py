"""CrewAI Flow orchestration for investigations (SRD 6.1, FR-05, FR-08).

SentinelOpsFlow formalizes the investigation pipeline as a CrewAI Flow:

    intake -> collect_findings (3 domain agents, parallel)
           -> analyze_root_causes (with bounded extra-evidence cycles)
           -> route -> propose_remediation

LLM-backed analysis is used when available; every stage falls back to the
deterministic analyzer. Agent execution tracking is delegated to a
service-provided `tracked` callable so DB records stay consistent.
"""

import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from pydantic import BaseModel, Field

from app.agents import analysis
from app.schemas import RCAOutput

logger = logging.getLogger(__name__)

EVIDENCE_AGENTS = ["log_investigator", "deployment_analyst", "infrastructure_analyst"]

try:
    from crewai.flow.flow import Flow, listen, router, start

    FLOW_AVAILABLE = True
except ImportError:  # crewai not installed: module still imports, flow unusable
    FLOW_AVAILABLE = False

    class _FlowBase:
        def __class_getitem__(cls, _item):
            return cls

    Flow = _FlowBase  # type: ignore[assignment]

    def start(*_a, **_k):
        return lambda f: f

    def listen(*_a, **_k):
        return lambda f: f

    def router(*_a, **_k):
        return lambda f: f


class InvestigationState(BaseModel):
    model_config = {"arbitrary_types_allowed": True}

    incident_id: str = ""
    incident: dict[str, Any] = Field(default_factory=dict)
    investigation_id: str = ""
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    findings: dict[str, Any] = Field(default_factory=dict)
    rca: dict[str, Any] | None = None
    remediation: dict[str, Any] | None = None
    similar_incidents: list[dict[str, Any]] = Field(default_factory=list)
    iteration: int = 0
    max_cycles: int = 3
    status: str = "running"
    errors: list[str] = Field(default_factory=list)


class SentinelOpsFlow(Flow[InvestigationState]):
    """Deterministic-orchestrated investigation flow.

    Context callables are injected via configure() (not part of Flow state):
      investigator  - LLMInvestigator or None
      tracked       - (agent_name, callable) -> result; records AgentExecution
      collect_fn    - (incident) -> list[raw evidence items] for extra cycles
      persist_fn    - (raw items) -> list[evidence dicts with ids]
    """

    def configure(self, *, incident: dict, investigation_id: str,
                  evidence: list[dict], investigator, tracked: Callable,
                  collect_fn: Callable | None = None,
                  persist_fn: Callable | None = None,
                  similar_incidents: list[dict] | None = None,
                  max_cycles: int = 3) -> None:
        self.flow_incident = incident
        self.flow_investigation_id = investigation_id
        self.flow_evidence = evidence
        self.flow_investigator = investigator
        self.flow_tracked = tracked
        self.flow_collect_fn = collect_fn
        self.flow_persist_fn = persist_fn
        self.flow_similar = similar_incidents or []
        self.flow_max_cycles = max_cycles

    # ------------------------------------------------------------------

    @start()
    def intake(self) -> None:
        self.state.incident_id = self.flow_incident.get("id", "")
        self.state.incident = self.flow_incident
        self.state.investigation_id = self.flow_investigation_id
        self.state.evidence = list(self.flow_evidence)
        self.state.similar_incidents = list(self.flow_similar)
        self.state.max_cycles = self.flow_max_cycles
        self.state.iteration = 1
        self.state.status = "analyzing"

    # -- Stage: parallel domain analysis ---------------------------------

    @listen(intake)
    def collect_findings(self) -> None:
        det = analysis.build_agent_findings(self.state.incident, self.state.evidence)

        def run_one(name: str):
            def stage():
                if self.flow_investigator is not None:
                    try:
                        return self.flow_investigator.analyze_domain(
                            name, self.state.incident, self.state.evidence)
                    except Exception:
                        logger.exception("LLM domain analysis failed for %s", name)
                return det[name]
            return self.flow_tracked(name, stage)

        with ThreadPoolExecutor(max_workers=len(EVIDENCE_AGENTS)) as pool:
            futures = {n: pool.submit(run_one, n) for n in EVIDENCE_AGENTS}
            for name, fut in futures.items():
                try:
                    result = fut.result()
                except Exception as exc:  # tracked itself failed
                    self.state.errors.append(f"{name}: {exc}")
                    result = det[name]
                self.state.findings[name] = (
                    result.model_dump() if hasattr(result, "model_dump") else result
                )

    # -- Stage: root cause analysis with bounded extra-evidence cycles -----

    def _rca_stage(self):
        def stage():
            if self.flow_investigator is not None:
                try:
                    return self.flow_investigator.analyze_rca(
                        self.state.incident, self.state.findings, self.state.evidence,
                        similar=self.state.similar_incidents)
                except Exception:
                    logger.exception("LLM RCA failed; deterministic fallback")
            return analysis.analyze_root_causes(
                self.state.incident, self.state.evidence, self.state.findings)
        return self.flow_tracked("root_cause_analyst", stage)

    def _extra_cycle(self) -> None:
        """FR-08: gather additional evidence and re-run domain analysis."""
        if self.flow_collect_fn is None or self.flow_persist_fn is None:
            return
        try:
            raw = self.flow_collect_fn(self.state.incident)
            new_items = self.flow_persist_fn(raw) or []
            seen = {(e["source_type"], e["service_name"], e["description"])
                    for e in self.state.evidence}
            added = [e for e in new_items
                     if (e["source_type"], e["service_name"], e["description"]) not in seen]
            if not added:
                return
            self.state.evidence.extend(added)
            self.collect_findings()  # direct re-run for this cycle
        except Exception:
            logger.exception("extra investigation cycle failed")
            self.state.errors.append("extra_cycle_failed")

    @listen(collect_findings)
    def analyze_root_causes(self) -> None:
        while True:
            rca = self._rca_stage()
            if rca is None:
                self.state.rca = None
                self.state.status = "failed"
                return
            self.state.rca = rca.model_dump() if hasattr(rca, "model_dump") else rca
            needs_more = bool(getattr(rca, "needs_more_evidence", False))
            if not needs_more or self.state.iteration >= self.state.max_cycles:
                break
            self.state.iteration += 1
            self._extra_cycle()
        self.state.status = "diagnosed" if self.state.rca else "failed"

    # -- Stage: routing + remediation --------------------------------------

    @router(analyze_root_causes)
    def next_step(self) -> str:
        return "propose_remediation" if self.state.rca else "finalize"

    @listen("propose_remediation")
    def remediation(self) -> None:
        rca_obj = RCAOutput.model_validate(self.state.rca) if self.state.rca else None

        def stage():
            if rca_obj is not None and self.flow_investigator is not None:
                try:
                    draft = self.flow_investigator.propose_remediation(
                        self.state.incident, rca_obj)
                    return draft.model_dump()
                except Exception:
                    logger.exception("LLM remediation failed; deterministic fallback")
            return analysis.generate_remediation(rca_obj) if rca_obj else None

        result = self.flow_tracked("remediation_agent", stage)
        self.state.remediation = result

    @listen("finalize")
    def finish(self) -> None:
        if not self.state.rca:
            self.state.status = "failed"
