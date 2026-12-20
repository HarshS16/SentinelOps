"""Simulated telemetry source for SentinelOps investigations.

In the MVP this module stands in for real observability integrations
(Prometheus, log aggregation, deployment history). Each fault-injection
scenario (FI-01..FI-08 from the SRD) has a canned evidence profile with a
known ground-truth cause. Later phases replace these with real queries.
"""

import hashlib
import os
from datetime import datetime, timedelta, timezone

from app.agents import live

SCENARIOS: dict[str, dict] = {
    "slow_db_query": {
        "ground_truth": "A slow database query on the orders table is causing elevated API latency.",
        "logs": [
            {"level": "WARN", "service": "order-service", "message": "slow query detected: SELECT * FROM orders WHERE user_id=$1 duration=4.8s"},
            {"level": "WARN", "service": "order-service", "message": "request latency p99 above threshold: 5.2s"},
        ],
        "metrics": [
            {"name": "http_request_duration_p99_seconds", "service": "api-gateway", "value": 5.2},
            {"name": "postgres_query_duration_seconds", "service": "postgres", "value": 4.8},
        ],
        "deployments": [],
        "traces": [{"service": "order-service", "span": "db.query.orders", "duration_ms": 4800}],
    },
    "db_connection_exhaustion": {
        "ground_truth": "Database connection pool exhaustion is rejecting new connections.",
        "logs": [
            {"level": "ERROR", "service": "order-service", "message": "FATAL: remaining connection slots are reserved for non-replication superuser connections"},
            {"level": "ERROR", "service": "payment-service", "message": "psycopg.OperationalError: connection pool exhausted, timeout after 30s"},
        ],
        "metrics": [
            {"name": "postgres_connections_active", "service": "postgres", "value": 498},
            {"name": "postgres_connections_max", "service": "postgres", "value": 500},
        ],
        "deployments": [],
        "traces": [{"service": "order-service", "span": "db.acquire_connection", "duration_ms": 30000, "error": True}],
    },
    "payment_timeout": {
        "ground_truth": "Payment service upstream calls are timing out, failing checkout requests.",
        "logs": [
            {"level": "ERROR", "service": "order-service", "message": "payment request timed out after 10s: POST /payments/charge"},
            {"level": "WARN", "service": "payment-service", "message": "upstream processor slow to respond"},
        ],
        "metrics": [
            {"name": "payment_request_duration_p95_seconds", "service": "payment-service", "value": 10.1},
            {"name": "checkout_error_rate", "service": "api-gateway", "value": 0.34},
        ],
        "deployments": [],
        "traces": [{"service": "order-service", "span": "payment.charge", "duration_ms": 10000, "error": True}],
    },
    "redis_unavailable": {
        "ground_truth": "Redis cache is unreachable; services are falling back to slower paths.",
        "logs": [
            {"level": "ERROR", "service": "api-gateway", "message": "redis.exceptions.ConnectionError: Error connecting to localhost:6379"},
            {"level": "WARN", "service": "order-service", "message": "cache miss fallback engaged, latency increased"},
        ],
        "metrics": [
            {"name": "redis_up", "service": "redis", "value": 0},
            {"name": "cache_hit_ratio", "service": "api-gateway", "value": 0.02},
        ],
        "deployments": [],
        "traces": [{"service": "api-gateway", "span": "cache.get", "duration_ms": 5000, "error": True}],
    },
    "high_cpu": {
        "ground_truth": "CPU saturation on order-service is degrading response times.",
        "logs": [
            {"level": "WARN", "service": "order-service", "message": "event loop lag detected: 850ms"},
        ],
        "metrics": [
            {"name": "process_cpu_percent", "service": "order-service", "value": 98.4},
            {"name": "http_request_duration_p99_seconds", "service": "order-service", "value": 3.1},
        ],
        "deployments": [],
        "traces": [],
    },
    "memory_growth": {
        "ground_truth": "Memory leak in inventory-service is causing growing RSS and GC pressure.",
        "logs": [
            {"level": "WARN", "service": "inventory-service", "message": "GC pause exceeded 500ms"},
        ],
        "metrics": [
            {"name": "process_resident_memory_bytes", "service": "inventory-service", "value": 3.9e9},
            {"name": "process_resident_memory_bytes", "service": "inventory-service", "value": 1.2e9, "baseline": True},
        ],
        "deployments": [],
        "traces": [],
    },
    "deploy_regression": {
        "ground_truth": "A recent deployment introduced a null-dereference bug in order validation.",
        "logs": [
            {"level": "ERROR", "service": "order-service", "message": "AttributeError: 'NoneType' object has no attribute 'sku' at order_service/validate.py:42"},
            {"level": "ERROR", "service": "api-gateway", "message": "HTTP 500 spike after deploy order-service:v1.4.2"},
        ],
        "metrics": [
            {"name": "http_5xx_rate", "service": "order-service", "value": 0.41},
        ],
        "deployments": [
            {"service": "order-service", "version": "v1.4.2", "commit": "a1b2c3d", "deployed_at": "-25m", "author": "dev-x", "changed_files": ["order_service/validate.py", "order_service/routes.py"]},
            {"service": "payment-service", "version": "v2.0.1", "commit": "e4f5g6h", "deployed_at": "-3h", "author": "dev-y", "changed_files": ["payments/refunds.py"]},
        ],
        "traces": [{"service": "order-service", "span": "order.validate", "duration_ms": 12, "error": True}],
    },
    "inventory_failure": {
        "ground_truth": "Inventory service is failing, blocking order placement.",
        "logs": [
            {"level": "ERROR", "service": "order-service", "message": "inventory check failed: HTTP 503 from inventory-service"},
            {"level": "ERROR", "service": "inventory-service", "message": "unhandled exception in stock reservation"},
        ],
        "metrics": [
            {"name": "http_5xx_rate", "service": "inventory-service", "value": 0.62},
            {"name": "order_placement_failures", "service": "order-service", "value": 57},
        ],
        "deployments": [],
        "traces": [{"service": "order-service", "span": "inventory.reserve", "duration_ms": 230, "error": True}],
    },
}

DEFAULT_SCENARIO = {
    "ground_truth": "Insufficient evidence to determine a definitive root cause; manual investigation required.",
    "logs": [{"level": "ERROR", "service": "unknown", "message": "unclassified error reported by alert"}],
    "metrics": [],
    "deployments": [],
    "traces": [],
}


# error_category aliases -> canonical scenario key (normalized: lower, _ separated)
CATEGORY_ALIASES = {
    "upstream_timeout": "payment_timeout",
    "payment_gateway_timeout": "payment_timeout",
    "processor_timeout": "payment_timeout",
    "cache_outage": "redis_unavailable",
    "redis_down": "redis_unavailable",
    "redis_connection_error": "redis_unavailable",
    "cache_connection_errors": "redis_unavailable",
    "cpu_saturation": "high_cpu",
    "cpu_spike": "high_cpu",
    "cpu_saturation_events": "high_cpu",
    "memory_leak": "memory_growth",
    "memory_growth_event": "memory_growth",
    "memory_growth_events": "memory_growth",
    "bad_deploy": "deploy_regression",
    "deployment_regression": "deploy_regression",
    "code_regression": "deploy_regression",
    "bad_deployment": "deploy_regression",
    "inventory_down": "inventory_failure",
    "stock_service_failure": "inventory_failure",
    "inventory_service_failure": "inventory_failure",
    "inventory_service_down": "inventory_failure",
    "db_pool_exhausted": "db_connection_exhaustion",
    "connection_exhaustion": "db_connection_exhaustion",
    "db_connection_pool_exhausted": "db_connection_exhaustion",
    "postgres_connection_limit": "db_connection_exhaustion",
    "db_slow": "slow_db_query",
    "slow_query": "slow_db_query",
    "database_slow_query": "slow_db_query",
    "slow_db_queries": "slow_db_query",
}


def _scenario_for(incident: dict) -> dict:
    key = (incident.get("error_category") or "").lower().replace(" ", "_").replace("-", "_")
    key = CATEGORY_ALIASES.get(key, key)
    if key in SCENARIOS:
        return SCENARIOS[key]
    # keyword fallback
    text = f"{incident.get('title', '')} {incident.get('description', '')}".lower()
    for name, scenario in SCENARIOS.items():
        if name.replace("_", " ") in text or name in text:
            return scenario
    return DEFAULT_SCENARIO


def _seed(incident_id: str) -> int:
    return int(hashlib.sha256(incident_id.encode()).hexdigest()[:8], 16)


def _ts(seed: int, minutes_ago: int) -> datetime:
    base = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return base + timedelta(seconds=seed % 60)


def collect_evidence(incident: dict) -> list[dict]:
    """Return normalized evidence items for an incident.

    Each item: {source_type, service_name, description, observed_at,
    severity, reference, metadata}

    SHOPFLOW_LIVE=auto (default) queries running ShopFlow services first and
    falls back to the simulated scenario data when they are unreachable.
    """
    mode = os.environ.get("SHOPFLOW_LIVE", "auto").lower()
    if mode != "off":
        live_items = live.collect_live_evidence(incident)
        if live_items:
            return live_items
    scenario = _scenario_for(incident)
    seed = _seed(incident.get("id", "unknown"))
    out: list[dict] = []
    affected = incident.get("affected_service", "unknown")

    for i, entry in enumerate(scenario["logs"]):
        out.append({
            "source_type": "logs",
            "service_name": entry.get("service", affected),
            "description": f"[{entry['level']}] {entry['message']}",
            "observed_at": _ts(seed + i, 5 + i),
            "severity": "error" if entry["level"] == "ERROR" else "warning",
            "reference": f"log://{entry.get('service', affected)}/{seed + i}",
            "metadata": {"level": entry["level"]},
        })

    for i, entry in enumerate(scenario["metrics"]):
        out.append({
            "source_type": "metrics",
            "service_name": entry.get("service", affected),
            "description": f"{entry['name']} = {entry['value']}{' (baseline)' if entry.get('baseline') else ''}",
            "observed_at": _ts(seed + 100 + i, 3),
            "severity": "warning" if not entry.get("baseline") else "info",
            "reference": f"prometheus://{entry['name']}?service={entry.get('service', affected)}",
            "metadata": {"metric": entry["name"], "value": entry["value"], "baseline": bool(entry.get("baseline"))},
        })

    for i, entry in enumerate(scenario["deployments"]):
        out.append({
            "source_type": "deployments",
            "service_name": entry["service"],
            "description": f"Deploy {entry['service']}:{entry['version']} ({entry['commit']}) by {entry['author']} changed {entry['changed_files']}",
            "observed_at": _ts(seed + 200 + i, 30),
            "severity": "info",
            "reference": f"deploy://{entry['service']}/{entry['version']}",
            "metadata": entry,
        })

    for i, entry in enumerate(scenario["traces"]):
        out.append({
            "source_type": "traces",
            "service_name": entry["service"],
            "description": f"Trace span {entry['span']} took {entry['duration_ms']}ms{' (error)' if entry.get('error') else ''}",
            "observed_at": _ts(seed + 300 + i, 4),
            "severity": "error" if entry.get("error") else "info",
            "reference": f"trace://{entry['service']}/{seed + i}",
            "metadata": entry,
        })

    return out


def ground_truth_for(incident: dict) -> str | None:
    scenario = _scenario_for(incident)
    if scenario is DEFAULT_SCENARIO:
        return None
    return scenario["ground_truth"]
