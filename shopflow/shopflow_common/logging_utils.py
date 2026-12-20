"""Structured JSON logging + minimal in-memory metrics for ShopFlow services."""

import json
import logging
import sys
import time
from collections import defaultdict


class JSONFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(record.created)),
            "level": record.levelname,
            "service": getattr(record, "service", "unknown"),
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload)


def configure_logging(service_name: str, level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JSONFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
    # tag every record with the service name
    old_factory = logging.getLogRecordFactory()

    def factory(*args, **kwargs):
        record = old_factory(*args, **kwargs)
        record.service = service_name
        return record

    logging.setLogRecordFactory(factory)


class Metrics:
    """Tiny counter/gauge/histogram-ish registry exposed at /metrics."""

    def __init__(self) -> None:
        self._counters: dict[str, int] = defaultdict(int)
        self._gauges: dict[str, float] = {}
        self._observations: dict[str, dict[str, float]] = defaultdict(
            lambda: {"count": 0, "sum": 0.0, "max": 0.0}
        )

    def inc(self, name: str, amount: int = 1) -> None:
        self._counters[name] += amount

    def set_gauge(self, name: str, value: float) -> None:
        self._gauges[name] = value

    def observe(self, name: str, value: float) -> None:
        obs = self._observations[name]
        obs["count"] += 1
        obs["sum"] += value
        obs["max"] = max(obs["max"], value)

    def snapshot(self) -> dict:
        return {
            "counters": dict(self._counters),
            "gauges": dict(self._gauges),
            "observations": {k: dict(v) for k, v in self._observations.items()},
        }

    def prometheus_text(self) -> str:
        lines = []
        for name, value in sorted(self._counters.items()):
            lines.append(f"# TYPE {name} counter")
            lines.append(f"{name if name.endswith('_total') else name + '_total'} {value}")
        for name, value in sorted(self._gauges.items()):
            lines.append(f"# TYPE {name} gauge")
            lines.append(f"{name} {value}")
        for name, obs in sorted(self._observations.items()):
            lines.append(f"# TYPE {name} summary")
            lines.append(f'{name}_count {obs["count"]}')
            lines.append(f'{name}_sum {obs["sum"]}')
            lines.append(f'{name}_max {obs["max"]}')
        return "\n".join(lines) + "\n"


metrics = Metrics()
