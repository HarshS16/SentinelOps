"""Agent-layer tests: structured contracts, JSON extraction, fallback behavior."""

import pytest

from app.agents.analysis import AGENT_SOURCE_MAP, analyze_root_causes, build_agent_findings, generate_remediation
from app.agents.llm_investigator import LLMInvestigator, _extract_json
from app.schemas import AgentFinding, RCAOutput, RemediationDraft


def _evidence():
    return [
        {"id": "e1", "source_type": "logs", "service_name": "order-service",
         "description": "[ERROR] payment request timed out (event=payment_timeout)", "severity": "error",
         "metadata": {}},
        {"id": "e2", "source_type": "metrics", "service_name": "payment-service",
         "description": "payment-service metric payment_timeouts counter delta = 3", "severity": "warning",
         "metadata": {}},
        {"id": "e3", "source_type": "deployments", "service_name": "order-service",
         "description": "Deploy order-service:0.1.0 commit=init by system changed ['<bootstrap>']",
         "severity": "info", "metadata": {"deployed_at": "2026-01-01T00:00:00Z"}},
    ]


def test_agent_finding_contract():
    f = AgentFinding(summary="s", errors_found=["x"], evidence_ids=["e1"])
    assert f.evidence_ids == ["e1"]


def test_rca_and_remediation_contracts():
    rca = RCAOutput(diagnosis="d", confidence=0.5,
                    hypotheses=[{"description": "h", "confidence": 0.5}])
    draft = RemediationDraft(title="t", risk_level="low")
    assert draft.risk_level == "low"
    assert rca.hypotheses[0]["description"] == "h"


def test_extract_json():
    assert _extract_json('noise {"a": 1} trailing') == '{"a": 1}'
    with pytest.raises(ValueError):
        _extract_json("no json here")


def test_deterministic_findings_group_by_source():
    inc = {"id": "i1", "title": "t", "severity": "high",
           "affected_service": "order-service", "error_category": "payment_timeout"}
    findings = build_agent_findings(inc, _evidence())
    assert set(findings) == set(AGENT_SOURCE_MAP)
    assert "e1" in findings["log_investigator"].evidence_ids
    assert "e2" in findings["infrastructure_analyst"].evidence_ids
    assert findings["deployment_analyst"].evidence_ids == ["e3"]


def test_deterministic_rca_detects_payment_timeout():
    inc = {"id": "i1", "title": "t", "severity": "high",
           "affected_service": "order-service", "error_category": "payment_timeout"}
    findings = build_agent_findings(inc, _evidence())
    rca = analyze_root_causes(inc, _evidence(), findings)
    assert rca.hypotheses
    assert rca.hypotheses[0]["cause_id"] == "payment_timeout"
    rem = generate_remediation(rca)
    assert rem and "payment" in rem["title"].lower() or "processor" in rem["title"].lower()


def test_llm_investigator_unavailable_in_mock_mode(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    # force re-evaluation
    import app.agents.llm_investigator as mod
    inv = LLMInvestigator()
    assert inv.available() is False
