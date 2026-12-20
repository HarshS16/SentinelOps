"""Lightweight distributed tracing: W3C-style trace-id propagation via
x-trace-id headers, per-service span recording, GET /traces endpoint, and a
helper to inject trace headers into outbound httpx calls.

Each service keeps its own span store; the backend correlates spans across
services by trace_id. This stands in for OpenTelemetry until Phase 3's
collector is added.
"""

import contextvars
import logging
import time
import uuid
from collections import deque

from fastapi import FastAPI, Request
from starlette.middleware.base import BaseHTTPMiddleware

_service_name = "unknown"
_spans: deque[dict] = deque(maxlen=2000)
_ctx: contextvars.ContextVar[dict | None] = contextvars.ContextVar("trace_ctx", default=None)


def set_service_name(name: str) -> None:
    global _service_name
    _service_name = name


def current_trace_id() -> str | None:
    ctx = _ctx.get()
    return ctx["trace_id"] if ctx else None


def trace_headers() -> dict[str, str]:
    """Headers to propagate on outbound calls (order -> payment/inventory)."""
    ctx = _ctx.get()
    if not ctx:
        return {}
    return {
        "x-trace-id": ctx["trace_id"],
        "x-span-id": ctx.get("span_id", ""),
        "x-service-name": _service_name,
    }


class TraceMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        trace_id = request.headers.get("x-trace-id") or uuid.uuid4().hex[:16]
        span_id = uuid.uuid4().hex[:8]
        ctx = {"trace_id": trace_id, "span_id": span_id}
        token = _ctx.set(ctx)
        start = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["x-trace-id"] = trace_id
            return response
        finally:
            _ctx.reset(token)
            duration_ms = (time.perf_counter() - start) * 1000
            span_status = "ERROR" if status >= 500 else "OK"
            access = logging.getLogger("shopflow.access")
            extra = {"trace_id": trace_id}
            if status >= 500:
                access.error("%s %s -> %s (%.1fms)", request.method, request.url.path,
                             status, duration_ms, extra=extra)
            else:
                access.info("%s %s -> %s (%.1fms)", request.method, request.url.path,
                            status, duration_ms, extra=extra)
            _spans.append({
                "trace_id": trace_id,
                "span_id": span_id,
                "service": _service_name,
                "name": f"{request.method} {request.url.path}",
                "duration_ms": round(duration_ms, 2),
                "status": span_status,
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()),
            })


def query(limit: int = 100, errors_only: bool = False) -> list[dict]:
    out = list(reversed(_spans))
    if errors_only:
        out = [s for s in out if s["status"] == "ERROR"]
    return out[:limit]


def add_trace_endpoints(app: FastAPI) -> None:
    @app.get("/traces", include_in_schema=False)
    def traces(limit: int = 100, errors_only: bool = False):
        return {"service": _service_name, "spans": query(limit, errors_only)}
