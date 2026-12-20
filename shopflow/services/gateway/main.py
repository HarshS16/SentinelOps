import logging
import os
import time

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel

from shopflow_common.admin import admin_router
from shopflow_common.faults import registry
from shopflow_common.logging_utils import metrics
from shopflow_common.observability import setup_observability

SERVICE_NAME = "api-gateway"
logger = logging.getLogger(__name__)

ORDER_URL = os.environ.get("ORDER_SERVICE_URL", "http://localhost:8002")
ORDER_TIMEOUT = float(os.environ.get("ORDER_TIMEOUT", "20"))

app = FastAPI(title="ShopFlow API Gateway")
app.include_router(admin_router)
setup_observability(app, SERVICE_NAME)

# Simple in-process cache; Redis-backed when REDIS_URL is reachable (Phase 3).
_cache: dict[str, tuple[float, object]] = {}
CACHE_TTL = 30.0


def _cache_get(key: str):
    """FI-04: simulates Redis outage — raises ConnectionError like redis-py would."""
    if registry.is_active("FI-04"):
        metrics.inc("cache_connection_errors")
        logger.error("redis.exceptions.ConnectionError: Error connecting to redis:6379 "
                     "(fault FI-04)", extra={"event": "redis_unavailable"})
        raise ConnectionError("Error 111 connecting to redis:6379 (fault FI-04)")
    entry = _cache.get(key)
    if entry and entry[0] > time.time():
        metrics.inc("cache_hits")
        return entry[1]
    metrics.inc("cache_misses")
    return None


def _cache_set(key: str, value: object) -> None:
    if registry.is_active("FI-04"):
        return  # writes silently dropped while cache is down
    _cache[key] = (time.time() + CACHE_TTL, value)


@app.get("/health")
def health():
    return {"status": "ok", "service": SERVICE_NAME, "active_faults": registry.active()}


@app.get("/cache/products/{sku}")
def get_product(sku: str):
    """Cached catalog lookup; FI-04 degrades to slow direct path."""
    try:
        cached = _cache_get(f"product:{sku}")
        if cached is not None:
            return {"sku": sku, "name": f"Product {sku}", "cached": True}
    except ConnectionError:
        # degraded path: pretend to hit a slow origin
        metrics.inc("cache_fallback_slow_path")
        time.sleep(2.0)
        return {"sku": sku, "name": f"Product {sku}", "cached": False, "degraded": True}

    result = {"sku": sku, "name": f"Product {sku}", "price_cents": 1000}
    _cache_set(f"product:{sku}", result)
    return result


class CheckoutRequest(BaseModel):
    customer_id: str
    items: list[dict]


@app.post("/checkout", status_code=201)
async def checkout(payload: CheckoutRequest, request: Request):
    """FI-05: CPU burn; FI-06: memory growth; otherwise proxy to order-service."""
    if registry.is_active("FI-05"):
        metrics.inc("cpu_saturation_events")
        logger.warning("event loop lag detected: CPU saturation (fault FI-05)",
                       extra={"event": "high_cpu"})
        deadline = time.time() + 2.0
        while time.time() < deadline:  # noqa: S110 - deliberate busy loop for fault injection
            pass

    if registry.is_active("FI-06"):
        metrics.inc("memory_growth_events")
        logger.warning("RSS growth detected: possible memory leak (fault FI-06)",
                       extra={"event": "memory_growth"})
        request.state._leak = bytearray(64 * 1024 * 1024)  # retained per-request-ish

    try:
        async with httpx.AsyncClient(timeout=ORDER_TIMEOUT) as client:
            resp = await client.post(
                f"{ORDER_URL}/orders",
                json={"customer_id": payload.customer_id, "items": payload.items},
            )
    except httpx.TimeoutException:
        metrics.inc("upstream_timeouts")
        raise HTTPException(504, "order service timed out")

    metrics.inc("checkout_requests")
    if resp.status_code >= 400:
        metrics.inc("checkout_failures")
        raise HTTPException(resp.status_code, resp.text)
    return resp.json()


@app.get("/orders/{order_id}")
async def get_order(order_id: str):
    async with httpx.AsyncClient(timeout=ORDER_TIMEOUT) as client:
        resp = await client.get(f"{ORDER_URL}/orders/{order_id}")
    if resp.status_code == 404:
        raise HTTPException(404, "order not found")
    if resp.status_code >= 400:
        raise HTTPException(resp.status_code, resp.text)
    return resp.json()


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8001")))
