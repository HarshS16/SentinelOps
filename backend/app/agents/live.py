"""Live evidence collection from running ShopFlow services.

Queries each service's /health (active fault state) and /metrics.json
(counters, gauges, latency observations). Used instead of the simulated
telemetry when the services are reachable (SHOPFLOW_LIVE=auto|on|off).
"""

import os
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

DEFAULT_SERVICES = {
    "api-gateway": 8001,
    "order-service": 8002,
    "payment-service": 8003,
    "inventory-service": 8004,
}

TIMEOUT = float(os.environ.get("SHOPFLOW_TIMEOUT", "1.5"))

# Mirrors shopflow_common.faults.FAULT_SPECS ids -> scenario names.
FAULT_NAMES = {
    "FI-01": "slow_db_query",
    "FI-02": "db_connection_exhaustion",
    "FI-03": "payment_timeout",
    "FI-04": "redis_unavailable",
    "FI-05": "high_cpu",
    "FI-06": "memory_growth",
    "FI-07": "deploy_regression",
    "FI-08": "inventory_failure",
}


def _service_urls() -> dict[str, str]:
    """SHOPFLOW_SERVICES='name=url,name=url' overrides; else localhost ports."""
    raw = os.environ.get("SHOPFLOW_SERVICES", "")
    if raw:
        out = {}
        for pair in raw.split(","):
            name, _, url = pair.partition("=")
            if name and url:
                out[name.strip()] = url.strip()
        if out:
            return out
    base = os.environ.get("SHOPFLOW_BASE_URL", "http://localhost")
    return {name: f"{base}:{port}" for name, port in DEFAULT_SERVICES.items()}


# Counter baselines for delta computation: cumulative counters are converted
# to "events since last collection" so stale faults don't pollute new
# investigations (mirrors what Prometheus rate() would give).
_prev_counters: dict[tuple[str, str], float] = {}


def _counter_deltas(service: str, metrics: dict[str, Any]) -> list[tuple[str, float]]:
    deltas = []
    for name, value in metrics.get("counters", {}).items():
        if not value:
            continue
        key = (service, name)
        value = float(value)
        prev = _prev_counters.get(key)
        _prev_counters[key] = value
        if prev is None:
            continue  # first sighting: establish baseline, don't emit history
        delta = value - prev
        if delta > 0:
            deltas.append((name, delta))
    return deltas


def _cutoff(incident: dict | None) -> datetime:
    """Evidence window: incident start minus lookback, else last 15 minutes."""
    started = (incident or {}).get("started_at")
    if isinstance(started, str):
        try:
            started = datetime.fromisoformat(started.replace("Z", "+00:00"))
        except ValueError:
            started = None
    if isinstance(started, datetime):
        if started.tzinfo is None:
            started = started.replace(tzinfo=UTC)
        return started - timedelta(minutes=10)
    return datetime.now(UTC) - timedelta(minutes=15)


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def _interesting(metrics: dict[str, Any]) -> list[tuple[str, float]]:
    """Gauges are emitted absolute; counters go through _counter_deltas."""
    return [(name, float(v)) for name, v in metrics.get("gauges", {}).items()]


def collect_live_evidence(incident: dict | None = None) -> list[dict]:
    """Return normalized evidence items from live ShopFlow services.

    Returns [] when no service is reachable so callers can fall back to the
    simulated telemetry source.
    """
    evidence: list[dict] = []
    reachable = 0
    now = datetime.now(UTC)
    cutoff = _cutoff(incident)

    with httpx.Client(timeout=TIMEOUT) as client:
        for service, base in _service_urls().items():
            health = None
            try:
                health = client.get(f"{base}/health").json()
                reachable += 1
            except Exception:
                continue

            active_faults = health.get("active_faults", [])
            for fid in active_faults:
                fname = FAULT_NAMES.get(fid, fid.lower())
                evidence.append({
                    "source_type": "deployments",
                    "service_name": service,
                    "description": (
                        f"Active change {fid} ({fname}) deployed on {service}; "
                        "symptoms observed after this change"
                    ),
                    "observed_at": now,
                    "severity": "warning",
                    "reference": f"http://{base}/health#faults",
                    "metadata": {"active_fault": fid},
                })

            try:
                metrics = client.get(f"{base}/metrics.json").json()
            except Exception:
                metrics = {}
            metric_items = [(n, v, "counter delta") for n, v in _counter_deltas(service, metrics)]
            metric_items += [(n, v, "gauge") for n, v in _interesting(metrics)]
            for name, value, kind in metric_items:
                severity = "warning" if any(
                    k in name for k in ("fail", "error", "timeout", "exhaust", "burn", "growth")
                ) else "info"
                evidence.append({
                    "source_type": "metrics",
                    "service_name": service,
                    "description": f"{service} metric {name} {kind} = {value:g}",
                    "observed_at": now,
                    "severity": severity,
                    "reference": f"{base}/metrics#{name}",
                    "metadata": {"metric": name, "value": value},
                })

            # latency observations summary
            for name, obs in metrics.get("observations", {}).items():
                if obs.get("count"):
                    evidence.append({
                        "source_type": "metrics",
                        "service_name": service,
                        "description": (
                            f"{service} {name}: count={obs['count']:g} "
                            f"avg={obs['sum'] / obs['count']:.3f}s max={obs['max']:.3f}s"
                        ),
                        "observed_at": now,
                        "severity": "info",
                        "reference": f"{base}/metrics#{name}",
                        "metadata": {"metric": name, **obs},
                    })

            # structured logs (WARNING+) from the service log store
            try:
                logs = client.get(f"{base}/logs", params={"min_level": "WARNING", "limit": 50}).json()
            except Exception:
                logs = {"entries": []}
            for entry in logs.get("entries", []):
                ts = _parse_ts(entry.get("ts"))
                if ts and ts < cutoff:
                    continue  # stale log outside the investigation window
                event = entry.get("event")
                desc = f"[{entry.get('level')}] {entry.get('message')}"
                if event:
                    desc += f" (event={event})"
                if entry.get("trace_id"):
                    desc += f" trace={entry['trace_id']}"
                evidence.append({
                    "source_type": "logs",
                    "service_name": service,
                    "description": desc,
                    "observed_at": now,
                    "severity": "error" if entry.get("level") == "ERROR" else "warning",
                    "reference": f"{base}/logs",
                    "metadata": {"event": event, "trace_id": entry.get("trace_id"),
                                 "log_ts": entry.get("ts")},
                })

            # error spans from the service trace store
            try:
                traces = client.get(f"{base}/traces",
                                    params={"limit": 50, "errors_only": "true"}).json()
            except Exception:
                traces = {"spans": []}
            for span in traces.get("spans", []):
                ts = _parse_ts(span.get("ts"))
                if ts and ts < cutoff:
                    continue
                evidence.append({
                    "source_type": "traces",
                    "service_name": service,
                    "description": (
                        f"{service} span {span.get('name')} took {span.get('duration_ms')}ms "
                        f"status={span.get('status')} trace_id={span.get('trace_id')}"
                    ),
                    "observed_at": now,
                    "severity": "error",
                    "reference": f"{base}/traces",
                    "metadata": {"trace_id": span.get("trace_id"),
                                 "span_id": span.get("span_id"),
                                 "duration_ms": span.get("duration_ms")},
                })

            # deployment ledger
            try:
                deploys = client.get(f"{base}/deployments", params={"limit": 20}).json()
            except Exception:
                deploys = {"deployments": []}
            for dep in deploys.get("deployments", []):
                evidence.append({
                    "source_type": "deployments",
                    "service_name": dep.get("service", service),
                    "description": (
                        f"Deploy {dep.get('service')}:{dep.get('version')} "
                        f"commit={dep.get('commit')} by {dep.get('author')} "
                        f"changed {dep.get('changed_files')} at {dep.get('deployed_at')}"
                    ),
                    "observed_at": now,
                    "severity": "info",
                    "reference": f"{base}/deployments",
                    "metadata": dep,
                })

    return evidence if reachable else []
