"""Evaluation dataset for SentinelOps (Phase 8).

Generates >=50 labeled scenarios over the FI-01..FI-08 fault catalogue plus
unclassified incidents. Each scenario is a full incident dict plus the
expected root-cause rule id produced by the deterministic analyzer.
"""

from __future__ import annotations

import itertools
from datetime import datetime, timedelta, timezone

# expected cause_id in analysis.CAUSE_RULES for each telemetry scenario key
SCENARIO_TO_CAUSE = {
    "slow_db_query": "slow_db_query",
    "db_connection_exhaustion": "db_connection_exhaustion",
    "payment_timeout": "payment_timeout",
    "redis_unavailable": "redis_unavailable",
    "high_cpu": "cpu_saturation",
    "memory_growth": "memory_leak",
    "deploy_regression": "deploy_regression",
    "inventory_failure": "inventory_failure",
}

SERVICES = ["api-gateway", "order-service", "payment-service", "inventory-service"]
SEVERITIES = ["low", "medium", "high", "critical"]

# Title/description phrasing variants per scenario — must NOT contain the
# scenario keyword itself when error_category is set (keeps selection honest).
PHRASES = {
    "slow_db_query": [
        ("Checkout latency spike", "Users report checkout taking 5+ seconds to complete"),
        ("API p99 latency alert", "p99 response time above 5s on order endpoints"),
        ("Degraded checkout performance", "Orders API slow, customers abandoning carts"),
    ],
    "db_connection_exhaustion": [
        ("Database rejecting connections", "Services failing to acquire DB connections"),
        ("Postgres connection alerts", "Connection pool timeouts across order and payment"),
        ("DB connectivity outage", "New connections refused, requests erroring"),
    ],
    "payment_timeout": [
        ("Checkout payment failures", "Payments timing out during checkout flow"),
        ("Payment processor slow", "Charge requests hanging then failing"),
        ("Failed payment checkouts", "Customers cannot complete payment step"),
    ],
    "redis_unavailable": [
        ("Cache errors spiking", "Redis connection errors, fallback paths engaged"),
        ("Session cache unreachable", "Cache misses causing slow responses"),
        ("Redis outage detected", "Cache layer down, latency elevated"),
    ],
    "high_cpu": [
        ("Order service CPU pegged", "CPU at 98%, response times degrading"),
        ("Event loop lag warnings", "order-service saturated, requests queueing"),
        ("High load on orders API", "Compute exhaustion causing slow responses"),
    ],
    "memory_growth": [
        ("Inventory service memory climbing", "RSS growing, GC pauses frequent"),
        ("OOM risk on inventory", "Memory footprint tripled since last week"),
        ("GC pressure alerts", "inventory-service resident memory runaway"),
    ],
    "deploy_regression": [
        ("Errors after v1.4.2 deploy", "500s started right after latest release"),
        ("Post-deploy failure spike", "New deploy correlates with error onset"),
        ("Regression in order validation", "Validation errors since this morning's release"),
    ],
    "inventory_failure": [
        ("Cannot place orders", "Inventory checks failing with 503 errors"),
        ("Stock reservation broken", "Order placement blocked by inventory errors"),
        ("Inventory service down", "Checkout fails at stock reservation step"),
    ],
}

# error_category aliases that must resolve to the same scenario
CATEGORY_ALIASES = {
    "slow_db_query": ["slow_db_query", "slow-db-query", "slow db query"],
    "db_connection_exhaustion": ["db_connection_exhaustion", "db-pool-exhausted", "connection exhaustion"],
    "payment_timeout": ["payment_timeout", "payment-timeout", "upstream timeout"],
    "redis_unavailable": ["redis_unavailable", "redis-down", "cache outage"],
    "high_cpu": ["high_cpu", "cpu saturation", "cpu_saturation"],
    "memory_growth": ["memory_growth", "memory leak", "memory_growth_event"],
    "deploy_regression": ["deploy_regression", "bad deploy", "deployment regression"],
    "inventory_failure": ["inventory_failure", "inventory down", "stock service failure"],
}

UNKNOWN_CASES = [
    ("Mysterious intermittent failures", "Random errors with no clear pattern", "flaky_unknown"),
    ("Alert: service degraded", "Something seems off but telemetry is inconclusive", "unknown"),
    ("Unclassified production error", "Error reported by on-call, category TBD", "misc"),
    ("Vague customer complaints", "Users report problems, no technical details", "unknown_issue"),
]


def _incident(scenario_key: str, idx: int, *,
              title: str | None = None, description: str | None = None,
              category: str | None = None, service: str | None = None,
              severity: str | None = None, started_minutes_ago: int = 30) -> dict:
    phrases = PHRASES.get(scenario_key)
    if title is None and phrases:
        title, description = phrases[idx % len(phrases)]
    return {
        "id": f"eval-{scenario_key}-{idx:03d}",
        "title": title or f"{scenario_key} incident {idx}",
        "description": description or "",
        "severity": severity or SEVERITIES[idx % len(SEVERITIES)],
        "affected_service": service or SERVICES[idx % len(SERVICES)],
        "error_category": category if category is not None else scenario_key,
        "started_at": (datetime.now(timezone.utc) - timedelta(minutes=started_minutes_ago)).isoformat(),
    }


def build_dataset() -> list[dict]:
    """Return >=50 labeled eval scenarios."""
    scenarios: list[dict] = []
    idx = 0

    # 1) Canonical scenarios: 8 faults x 4 variants = 32
    for key, cause in SCENARIO_TO_CAUSE.items():
        for v in range(4):
            scenarios.append({
                "incident": _incident(key, idx, started_minutes_ago=10 + v * 15),
                "expected_cause": cause,
                "kind": "canonical",
            })
            idx += 1

    # 2) Category aliases + keyword fallback: 8 x 2 = 16
    for key, aliases in CATEGORY_ALIASES.items():
        for a in aliases[:2]:
            scenarios.append({
                "incident": _incident(key, idx, category=a,
                                      started_minutes_ago=45),
                "expected_cause": SCENARIO_TO_CAUSE[key],
                "kind": "alias",
            })
            idx += 1
        # keyword fallback: no usable category, scenario name in text
        phrase = {
            "slow_db_query": ("Slow DB query degradation", "Investigating slow database query latency"),
            "db_connection_exhaustion": ("DB connection exhaustion", "Database connection exhaustion errors everywhere"),
            "payment_timeout": ("Payment timeout spike", "Payment timeout errors across checkout"),
            "redis_unavailable": ("Redis unavailable", "Redis unavailable causing cache misses"),
            "high_cpu": ("High CPU alert", "High CPU saturation on order service"),
            "memory_growth": ("Memory growth detected", "Memory growth leak suspected in inventory"),
            "deploy_regression": ("Deploy regression", "Deploy regression after release"),
            "inventory_failure": ("Inventory failure", "Inventory failure blocking orders"),
        }[key]
        scenarios.append({
            "incident": _incident(key, idx, title=phrase[0], description=phrase[1],
                                  category="uncategorized", started_minutes_ago=60),
            "expected_cause": SCENARIO_TO_CAUSE[key],
            "kind": "keyword_fallback",
        })
        idx += 1

    # 3) Unclassified incidents: expect low confidence / needs_more_evidence
    for title, desc, cat in UNKNOWN_CASES:
        scenarios.append({
            "incident": _incident("unknown", idx, title=title, description=desc,
                                  category=cat, service="unknown",
                                  started_minutes_ago=20),
            "expected_cause": None,
            "kind": "unclassified",
        })
        idx += 1

    return scenarios


if __name__ == "__main__":
    ds = build_dataset()
    print(f"{len(ds)} scenarios")
    from collections import Counter
    print(Counter(s["kind"] for s in ds))
