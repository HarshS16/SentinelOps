"""Read-only evidence tools exposed to investigation agents.

These wrap the telemetry source. In later phases they will call real
Prometheus / log-store / GitHub APIs; the interface stays the same.
"""

import json
from typing import Any

from app.agents import telemetry


def query_application_logs(service: str, incident_id: str = "", error_category: str = "") -> str:
    """Query application logs for a service around an incident window."""
    incident = {"id": incident_id, "affected_service": service, "error_category": error_category}
    items = [e for e in telemetry.collect_evidence(incident) if e["source_type"] == "logs"]
    return json.dumps(items, default=str)


def query_infrastructure_metrics(service: str, incident_id: str = "", error_category: str = "") -> str:
    """Query infrastructure metrics (CPU, memory, latency, connections) for a service."""
    incident = {"id": incident_id, "affected_service": service, "error_category": error_category}
    items = [e for e in telemetry.collect_evidence(incident) if e["source_type"] == "metrics"]
    return json.dumps(items, default=str)


def get_deployment_history(service: str, incident_id: str = "", error_category: str = "") -> str:
    """Retrieve recent deployments and commits for a service."""
    incident = {"id": incident_id, "affected_service": service, "error_category": error_category}
    items = [e for e in telemetry.collect_evidence(incident) if e["source_type"] == "deployments"]
    return json.dumps(items, default=str)


def lookup_traces(service: str, incident_id: str = "", error_category: str = "") -> str:
    """Look up distributed traces for error spans on a service."""
    incident = {"id": incident_id, "affected_service": service, "error_category": error_category}
    items = [e for e in telemetry.collect_evidence(incident) if e["source_type"] == "traces"]
    return json.dumps(items, default=str)


AGENT_TOOLS: dict[str, list[Any]] = {
    "log_investigator": [query_application_logs, lookup_traces],
    "deployment_analyst": [get_deployment_history],
    "infrastructure_analyst": [query_infrastructure_metrics],
}
