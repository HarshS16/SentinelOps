"""One-call observability setup for ShopFlow services.

Wires: JSON logging + ring-buffer log store (/logs), trace-context
middleware + span store (/traces), deployment ledger (/deployments),
Prometheus metrics (/metrics), and request instrumentation.
"""

from fastapi import FastAPI

from shopflow_common import deploys, logsink, tracing
from shopflow_common.instrument import add_metrics_endpoints, instrument
from shopflow_common.logging_utils import configure_logging


def setup_observability(app: FastAPI, service_name: str) -> None:
    configure_logging(service_name)
    app.state.service_name = service_name

    logsink.attach()
    tracing.set_service_name(service_name)
    deploys.set_service_name(service_name)

    # metrics middleware first, tracing outermost so spans cover everything
    instrument(app)
    app.add_middleware(tracing.TraceMiddleware)

    add_metrics_endpoints(app)
    logsink.add_log_endpoints(app)
    tracing.add_trace_endpoints(app)
    deploys.add_deploy_endpoints(app)
