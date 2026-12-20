"""Shared FastAPI instrumentation: request counters, latency, status codes,
plus standard /metrics (Prometheus text) and /metrics.json endpoints."""

import time

from fastapi import FastAPI
from fastapi.responses import PlainTextResponse

from shopflow_common.logging_utils import metrics


def instrument(app: FastAPI) -> None:
    @app.middleware("http")
    async def _metrics_middleware(request, call_next):
        start = time.perf_counter()
        try:
            response = await call_next(request)
            status = response.status_code
        except Exception:
            status = 500
            raise
        finally:
            duration = time.perf_counter() - start
            metrics.inc("http_requests_total")
            metrics.inc(f"http_status_{status}_total")
            metrics.observe("http_request_duration_seconds", duration)
        return response


def add_metrics_endpoints(app: FastAPI) -> None:
    @app.get("/metrics", include_in_schema=False)
    def prometheus_metrics() -> PlainTextResponse:
        return PlainTextResponse(metrics.prometheus_text(), media_type="text/plain; version=0.0.4")

    @app.get("/metrics.json", include_in_schema=False)
    def json_metrics():
        return metrics.snapshot()
