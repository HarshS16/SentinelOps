import logging
import os
import time
import uuid
from datetime import UTC, datetime

import httpx
import uvicorn
from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel
from sqlalchemy import Column, DateTime, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Session

from shopflow_common import deploys, tracing
from shopflow_common.admin import FAULT_HOOKS, admin_router
from shopflow_common.db import make_engine, make_sessionmaker
from shopflow_common.faults import registry
from shopflow_common.logging_utils import metrics
from shopflow_common.observability import setup_observability

SERVICE_NAME = "order-service"
logger = logging.getLogger(__name__)

INVENTORY_URL = os.environ.get("INVENTORY_SERVICE_URL", "http://localhost:8004")
PAYMENT_URL = os.environ.get("PAYMENT_SERVICE_URL", "http://localhost:8003")
HTTP_TIMEOUT = float(os.environ.get("HTTP_TIMEOUT", "15"))


class Base(DeclarativeBase):
    pass


class Order(Base):
    __tablename__ = "orders"
    id = Column(String(32), primary_key=True)
    customer_id = Column(String(64), index=True)
    status = Column(String(20), default="pending")
    total_cents = Column(Integer, default=0)
    items_json = Column(Text, default="[]")
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))


engine = make_engine(SERVICE_NAME)
Base.metadata.create_all(engine)
SessionLocal = make_sessionmaker(engine)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


app = FastAPI(title="ShopFlow Order Service")
app.include_router(admin_router)
setup_observability(app, SERVICE_NAME)


def _on_fault_toggle(fault_id: str, enabled: bool) -> None:
    """FI-07 models a bad deployment: record it in the deploy ledger."""
    if fault_id == "FI-07" and enabled:
        deploys.record_deploy(
            "1.4.2-bad", ["order_service/validate.py", "order_service/routes.py"],
            author="dev-x", commit="a1b2c3d",
        )


FAULT_HOOKS.append(_on_fault_toggle)


class OrderItem(BaseModel):
    sku: str
    quantity: int
    unit_price_cents: int = 1000


class CreateOrderRequest(BaseModel):
    customer_id: str
    items: list[OrderItem]


@app.get("/health")
def health():
    return {"status": "ok", "service": SERVICE_NAME, "active_faults": registry.active()}


def _validate_order(items: list[OrderItem]) -> None:
    """FI-07 (deploy_regression): buggy validation path dereferences sku metadata."""
    for item in items:
        if registry.is_active("FI-07"):
            # regression: assumes every item carries metadata; plain dicts don't
            _ = item.sku.lower()  # noqa: F841 - kept simple; real bug would be attribute on None
            logger.error("AttributeError: 'NoneType' object has no attribute 'sku' "
                         "at order_service/validate.py:42 (fault FI-07)",
                         extra={"event": "deploy_regression"})
            raise AttributeError("'NoneType' object has no attribute 'sku'")
        if item.quantity <= 0:
            raise HTTPException(400, "quantity must be positive")


@app.post("/orders", status_code=201)
def create_order(payload: CreateOrderRequest, db: Session = Depends(get_db)):
    """Create an order: reserve inventory -> charge payment -> persist."""
    metrics.inc("order_requests")

    # FI-01: slow DB query path
    if registry.is_active("FI-01"):
        metrics.inc("slow_db_queries")
        logger.warning("slow query detected: orders lookup taking >4s (fault FI-01)",
                       extra={"event": "slow_db_query"})
        time.sleep(4.0)

    # FI-02: connection pool exhaustion simulation
    if registry.is_active("FI-02"):
        metrics.inc("db_pool_exhausted")
        logger.error("FATAL: remaining connection slots are reserved "
                     "(pool exhausted, fault FI-02)",
                     extra={"event": "db_connection_exhaustion"})
        raise HTTPException(503, "FATAL: remaining connection slots are reserved "
                                 "(pool exhausted, fault FI-02)")

    _validate_order(payload.items)
    if not payload.items:
        raise HTTPException(400, "order must contain at least one item")

    order_id = uuid.uuid4().hex[:16]
    total = sum(i.quantity * i.unit_price_cents for i in payload.items)

    headers = tracing.trace_headers()
    try:
        with httpx.Client(timeout=HTTP_TIMEOUT) as client:
            for item in payload.items:
                r = client.post(f"{INVENTORY_URL}/inventory/reserve",
                                json={"sku": item.sku, "quantity": item.quantity,
                                      "order_id": order_id}, headers=headers)
                if r.status_code >= 400:
                    metrics.inc("inventory_call_failures")
                    logger.warning("inventory reservation failed: %s", r.text[:200],
                                   extra={"event": "inventory_failure"})
                    raise HTTPException(502, f"inventory reservation failed: {r.text}")

            r = client.post(f"{PAYMENT_URL}/payments/charge",
                            json={"order_id": order_id, "amount_cents": total},
                            headers=headers)
            if r.status_code >= 400:
                metrics.inc("payment_call_failures")
                logger.warning("payment charge failed: %s", r.text[:200],
                               extra={"event": "payment_timeout"})
                raise HTTPException(502, f"payment charge failed: {r.text}")
    except httpx.TimeoutException:
        metrics.inc("payment_timeouts")
        logger.warning("payment request timed out after %.0fs", HTTP_TIMEOUT,
                       extra={"event": "payment_timeout"})
        raise HTTPException(504, "upstream service timed out")

    order = Order(id=order_id, customer_id=payload.customer_id, status="confirmed",
                  total_cents=total,
                  items_json=str([i.model_dump() for i in payload.items]))
    db.add(order)
    db.commit()
    metrics.inc("orders_created")
    return {"order_id": order.id, "status": order.status, "total_cents": order.total_cents}


@app.get("/orders/{order_id}")
def get_order(order_id: str, db: Session = Depends(get_db)):
    order = db.get(Order, order_id)
    if not order:
        raise HTTPException(404, "order not found")
    return {"id": order.id, "customer_id": order.customer_id, "status": order.status,
            "total_cents": order.total_cents, "items": order.items_json,
            "created_at": order.created_at.isoformat() if order.created_at else None}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8002")))
