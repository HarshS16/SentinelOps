"""In-process log store: captures structured log records into a ring buffer
exposed via GET /logs. Stands in for a real log shipper (Loki/ELK) in the
controlled environment; the query interface matches what agents need."""

import logging
import time
from collections import deque

LEVELS = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}

_store: deque[dict] = deque(maxlen=2000)


class RingBufferHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            _store.append({
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)),
                "level": record.levelname,
                "service": getattr(record, "service", "unknown"),
                "logger": record.name,
                "message": record.getMessage(),
                "event": getattr(record, "event", None),
                "trace_id": getattr(record, "trace_id", None),
                "exc": record.exc_text,
            })
        except Exception:
            pass


_sink = RingBufferHandler()
_attached = False


def attach() -> None:
    global _attached
    if not _attached:
        logging.getLogger().addHandler(_sink)
        _attached = True


def query(min_level: str = "INFO", limit: int = 100, contains: str | None = None) -> list[dict]:
    threshold = LEVELS.get(min_level.upper(), 20)
    out = [r for r in _store if LEVELS.get(r["level"], 20) >= threshold]
    if contains:
        needle = contains.lower()
        out = [r for r in out if needle in r["message"].lower() or needle in str(r.get("event") or "")]
    return list(reversed(out))[:limit]


def add_log_endpoints(app) -> None:
    @app.get("/logs", include_in_schema=False)
    def logs(min_level: str = "INFO", limit: int = 100, contains: str | None = None):
        return {"service": getattr(app.state, "service_name", "unknown"),
                "entries": query(min_level, min(limit, 500), contains)}
