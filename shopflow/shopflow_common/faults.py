"""Fault-injection registry (SRD 9.2, FI-01..FI-08).

Faults are process-local flags toggled via POST /admin/faults. They are only
meant for the controlled local environment — never enable in production.
"""

import threading
from dataclasses import dataclass


@dataclass(frozen=True)
class FaultSpec:
    id: str
    name: str
    description: str


FAULT_SPECS = [
    FaultSpec("FI-01", "slow_db_query", "Slow database query -> increased API latency"),
    FaultSpec("FI-02", "db_connection_exhaustion", "DB connection pool exhaustion -> connection failures"),
    FaultSpec("FI-03", "payment_timeout", "Payment service timeout -> failed checkout"),
    FaultSpec("FI-04", "redis_unavailable", "Redis unavailable -> cache errors / degraded latency"),
    FaultSpec("FI-05", "high_cpu", "High CPU utilization -> increased response times"),
    FaultSpec("FI-06", "memory_growth", "Memory growth -> increasing RSS"),
    FaultSpec("FI-07", "deploy_regression", "Recent deployment regression -> new app errors"),
    FaultSpec("FI-08", "inventory_failure", "Inventory service failure -> order processing failures"),
]


class FaultRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active: set[str] = set()

    def enable(self, fault_id: str) -> bool:
        fault_id = fault_id.upper()
        if fault_id not in {f.id for f in FAULT_SPECS}:
            return False
        with self._lock:
            self._active.add(fault_id)
        return True

    def disable(self, fault_id: str) -> bool:
        with self._lock:
            self._active.discard(fault_id.upper())
        return True

    def is_active(self, fault_id: str) -> bool:
        with self._lock:
            return fault_id.upper() in self._active

    def clear(self) -> None:
        with self._lock:
            self._active.clear()

    def active(self) -> list[str]:
        with self._lock:
            return sorted(self._active)


registry = FaultRegistry()
