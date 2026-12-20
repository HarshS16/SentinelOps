"""Deterministic analysis fallback used when no LLM is configured.

Implements the same contracts as the CrewAI agents (AgentFinding, RCAOutput)
so the investigation pipeline works end-to-end without API keys. When an LLM
is available, agents.py/flow.py can substitute LLM-backed reasoning; the
persistence layer is identical either way.
"""

import re
from typing import Any

from app.schemas import AgentFinding, RCAOutput

# Evidence-source ownership per SRD agent responsibilities.
AGENT_SOURCE_MAP = {
    "log_investigator": {"logs", "traces"},
    "deployment_analyst": {"deployments"},
    "infrastructure_analyst": {"metrics"},
}

# Ordered (pattern, cause, remediation template) rules evaluated against evidence text.
CAUSE_RULES: list[dict[str, Any]] = [
    {
        "id": "db_connection_exhaustion",
        "patterns": ["connection pool exhausted", "remaining connection slots", "connections_active", "acquire_connection", "db_pool_exhausted", "db_connection_exhaustion"],
        "cause": "Database connection pool exhaustion is rejecting new connections, causing cascading request failures.",
        "remediation": {
            "title": "Relieve database connection pressure",
            "description": "Restart or scale the affected service to release leaked connections, then reduce pool churn.",
            "risk_level": "medium",
            "technical_explanation": "Active connections are at/near the Postgres max; new acquisitions time out after 30s.",
            "expected_impact": "Restores database connectivity; checkout and order APIs recover.",
            "prerequisites": "Identify connection leak source (long-lived transactions or missing pool release).",
            "verification_steps": "Confirm postgres_connections_active drops below 80% of max; error rate returns to baseline.",
            "rollback_plan": "Revert any pool-size changes; restart is non-destructive.",
        },
    },
    {
        "id": "slow_db_query",
        "patterns": ["slow query", "query_duration", "duration=4", "duration_ms\": 4800", "slow_db_queries", "slow_db_query"],
        "cause": "A slow query on the orders table is inflating API latency (p99 ~5s).",
        "remediation": {
            "title": "Optimize the slow orders query",
            "description": "Add a covering index / rewrite the query, or enable a read replica for reporting paths.",
            "risk_level": "low",
            "technical_explanation": "postgres_query_duration_seconds ~4.8s dominates request latency.",
            "expected_impact": "p99 latency returns to sub-second range.",
            "prerequisites": "Confirm query plan with EXPLAIN ANALYZE in staging.",
            "verification_steps": "Compare p99 latency and slow-query log count before/after.",
            "rollback_plan": "Drop the added index if write throughput regresses.",
        },
    },
    {
        "id": "payment_timeout",
        "patterns": ["payment request timed out", "payment.charge", "payments/charge", "upstream processor", "payment_timeouts", "payment_timeout", "payment_call_failures", "upstream_timeouts"],
        "cause": "Payment service upstream calls time out, failing checkout requests.",
        "remediation": {
            "title": "Restore payment upstream connectivity",
            "description": "Fail over to the secondary payment processor or extend timeout with circuit-breaker fallback.",
            "risk_level": "high",
            "technical_explanation": "payment_request_duration_p95 ~10s triggers checkout_error_rate ~34%.",
            "expected_impact": "Checkout success rate recovers; failed payments stop accumulating.",
            "prerequisites": "Confirm secondary processor credentials and contract coverage.",
            "verification_steps": "Monitor checkout_error_rate and payment charge success for 15 minutes.",
            "rollback_plan": "Revert traffic split to primary processor if secondary error rate rises.",
        },
    },
    {
        "id": "redis_unavailable",
        "patterns": ["redis", "cache_hit_ratio", "ConnectionError: Error connecting to localhost:6379", "cache_connection_errors", "redis_unavailable", "cache_fallback"],
        "cause": "Redis cache is unreachable; requests fall back to slow paths, degrading latency.",
        "remediation": {
            "title": "Restore Redis availability",
            "description": "Restart the Redis container / fail over to replica, then verify cache hit ratio recovers.",
            "risk_level": "low",
            "technical_explanation": "redis_up=0 and cache_hit_ratio ~2% indicate full cache outage.",
            "expected_impact": "Latency returns to cached-path performance.",
            "prerequisites": "Confirm Redis data durability requirements before restart.",
            "verification_steps": "redis_up=1 and cache_hit_ratio back to baseline (>80%).",
            "rollback_plan": "Restart is non-destructive for cache-only data; AOF/RDB restore if needed.",
        },
    },
    {
        "id": "cpu_saturation",
        "patterns": ["process_cpu_percent", "event loop lag", "cpu", "cpu_saturation", "high_cpu"],
        "cause": "CPU saturation on the affected service is degrading response times.",
        "remediation": {
            "title": "Scale out / reduce CPU load",
            "description": "Add replicas or shed non-critical background work; profile hot paths if sustained.",
            "risk_level": "medium",
            "technical_explanation": "process_cpu_percent near 98% leaves no headroom for request handling.",
            "expected_impact": "Response latency and error rate normalize.",
            "prerequisites": "Confirm autoscaling limits and cost budget.",
            "verification_steps": "CPU < 70% sustained; p99 latency back to baseline.",
            "rollback_plan": "Scale-in replicas if cost or downstream load becomes an issue.",
        },
    },
    {
        "id": "memory_leak",
        "patterns": ["resident_memory", "memory", "GC pause", "memory_growth"],
        "cause": "Memory growth/leak in the affected service is causing GC pressure and slow responses.",
        "remediation": {
            "title": "Restart and patch memory leak",
            "description": "Rolling-restart the service to reclaim memory, then deploy a fix for the leaking code path.",
            "risk_level": "medium",
            "technical_explanation": "RSS grew ~3x over baseline with repeated GC pauses.",
            "expected_impact": "Latency stabilizes; OOM kills stop.",
            "prerequisites": "Capture heap profile before restart for postmortem.",
            "verification_steps": "RSS stable under baseline*1.5 for 30 minutes.",
            "rollback_plan": "Revert the patch deploy if error rate increases.",
        },
    },
    {
        "id": "deploy_regression",
        "patterns": ["deploy_regression", "AttributeError", "HTTP 500 spike", "regression", "changed_files"],
        "cause": "A recent deployment introduced a code regression causing the new errors.",
        "remediation": {
            "title": "Roll back the suspect deployment",
            "description": "Revert order-service to the previous known-good version, then fix forward.",
            "risk_level": "high",
            "technical_explanation": "Error onset correlates with deploy v1.4.2 which touched validation code.",
            "expected_impact": "500-rate returns to pre-deploy baseline.",
            "prerequisites": "Confirm rollback window and database migration compatibility.",
            "verification_steps": "http_5xx_rate < 1% for 15 minutes post-rollback.",
            "rollback_plan": "If rollback itself fails, redeploy last-known-good image tag.",
        },
    },
    {
        "id": "inventory_failure",
        "patterns": ["inventory service unavailable", "stock reservation", "order placement", "inventory_failure", "inventory_failures", "inventory_reservations failed", "503 from inventory"],
        "cause": "Inventory service failures are blocking order placement.",
        "remediation": {
            "title": "Restore inventory service",
            "description": "Restart inventory-service and inspect the unhandled exception in stock reservation.",
            "risk_level": "medium",
            "technical_explanation": "inventory-service 5xx rate ~62%; order placement failures spiking.",
            "expected_impact": "Order placement success recovers.",
            "prerequisites": "Check inventory DB connectivity before restart.",
            "verification_steps": "inventory 5xx rate < 2%; order_placement_failures stops growing.",
            "rollback_plan": "If restart fails, scale replicas and engage on-call.",
        },
    },
]


def build_agent_findings(incident: dict, evidence_items: list[dict]) -> dict[str, AgentFinding]:
    """Group evidence by owning agent and produce structured findings."""
    findings: dict[str, AgentFinding] = {}
    for agent, source_types in AGENT_SOURCE_MAP.items():
        owned = [e for e in evidence_items if e["source_type"] in source_types]
        errors = [e["description"] for e in owned if e.get("severity") in ("error", "warning")]
        services = sorted({e["service_name"] for e in owned})
        findings[agent] = AgentFinding(
            summary=f"{agent} reviewed {len(owned)} evidence items across {', '.join(services) or 'no services'}.",
            errors_found=errors[:20],
            affected_services=services,
            evidence_ids=[e["id"] for e in owned],
            potential_causes=[],
            missing_evidence=[] if owned else ["No evidence returned for this domain."],
        )
    return findings


def _deploy_in_window(e: dict, cutoff) -> bool:
    """Deployment evidence only counts if deployed within the incident window."""
    if e.get("source_type") != "deployments":
        return True
    meta = e.get("metadata") or {}
    deployed = meta.get("deployed_at")
    if not deployed:
        return True  # fault-state entries have no timestamp; always relevant
    try:
        from datetime import UTC, datetime
        dt = datetime.fromisoformat(str(deployed).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt >= cutoff
    except ValueError:
        return True


def _score_rule(rule: dict[str, Any], evidence_items: list[dict], cutoff=None) -> tuple[int, list[str], list[str]]:
    scored_items = [e for e in evidence_items
                    if cutoff is None or _deploy_in_window(e, cutoff)]
    haystack = " ".join(e["description"].lower() for e in scored_items)
    supporting = [e["id"] for e in scored_items
                  if any(p.lower() in haystack for p in rule["patterns"])]
    hits = sum(1 for p in rule["patterns"] if p.lower() in haystack)
    return hits, supporting, []


def analyze_root_causes(incident: dict, evidence_items: list[dict], findings: dict[str, AgentFinding]) -> RCAOutput:
    """Rank root-cause hypotheses from collected evidence (deterministic)."""
    from datetime import UTC, datetime, timedelta
    cutoff = None
    started = incident.get("started_at")
    if isinstance(started, str):
        try:
            cutoff = datetime.fromisoformat(started.replace("Z", "+00:00")) - timedelta(hours=1)
            if cutoff.tzinfo is None:
                cutoff = cutoff.replace(tzinfo=UTC)
        except ValueError:
            cutoff = None
    scored = []
    for rule in CAUSE_RULES:
        hits, supporting, contradicting = _score_rule(rule, evidence_items, cutoff)
        if hits > 0:
            # crude but explainable confidence: bounded by evidence coverage
            confidence = min(0.35 + 0.15 * hits, 0.9)
            scored.append((confidence, rule, supporting, contradicting))

    hypotheses = []
    for confidence, rule, supporting, contradicting in sorted(scored, key=lambda x: -x[0]):
        hypotheses.append({
            "description": rule["cause"],
            "cause_id": rule["id"],
            "confidence": round(confidence, 2),
            "supporting_evidence": supporting,
            "contradicting_evidence": contradicting,
            "missing_information": "Confirm with a targeted re-check of the implicated component." if confidence < 0.7 else "",
            "recommended_validation": "Re-run the failing request path and compare metrics.",
            "severity_impact": incident.get("severity", "medium"),
        })

    # Generic fallback hypotheses when rules don't fire
    if not hypotheses:
        hypotheses = [
            {
                "description": "Possible application-level defect in the affected service (unclassified).",
                "cause_id": "unknown_application_error",
                "confidence": 0.3,
                "supporting_evidence": [e["id"] for e in evidence_items if e["severity"] == "error"][:5],
                "contradicting_evidence": [],
                "missing_information": "Detailed stack traces and deployment correlation are needed.",
                "recommended_validation": "Collect fresh logs around the incident window.",
                "severity_impact": incident.get("severity", "medium"),
            },
            {
                "description": "Possible infrastructure degradation (resource exhaustion or dependency outage).",
                "cause_id": "infrastructure_degradation",
                "confidence": 0.2,
                "supporting_evidence": [],
                "contradicting_evidence": [],
                "missing_information": "Metric baselines for the affected service.",
                "recommended_validation": "Query Prometheus for saturation metrics.",
                "severity_impact": incident.get("severity", "medium"),
            },
        ]

    top = hypotheses[0]
    diagnosis = top["description"]
    needs_more = top["confidence"] < 0.5 or not evidence_items
    missing = "; ".join(h.get("missing_information", "") for h in hypotheses if h.get("missing_information"))

    return RCAOutput(
        hypotheses=hypotheses,
        diagnosis=diagnosis,
        confidence=top["confidence"],
        needs_more_evidence=needs_more,
        missing_information=missing,
        limitations="Deterministic rule-based analysis (mock LLM mode). Confidence is heuristic, not statistically calibrated.",
    )


def generate_remediation(rca: RCAOutput) -> dict[str, Any] | None:
    """Map the top hypothesis to a remediation proposal template."""
    if not rca.hypotheses:
        return None
    top = rca.hypotheses[0]
    for rule in CAUSE_RULES:
        if rule["id"] == top.get("cause_id"):
            rem = dict(rule["remediation"])
            rem["confidence_basis"] = f"Top hypothesis confidence {top.get('confidence', 0):.2f}"
            return rem
    return {
        "title": "Manual investigation required",
        "description": "No confident root cause was identified. Collect additional evidence before taking action.",
        "risk_level": "low",
        "technical_explanation": rca.diagnosis,
        "expected_impact": "None until a verified cause is established.",
        "prerequisites": "Complete the missing-evidence checklist.",
        "verification_steps": "Re-run investigation after collecting additional evidence.",
        "rollback_plan": "Not applicable — no automated action proposed.",
    }
