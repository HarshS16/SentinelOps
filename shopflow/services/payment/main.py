import logging
import os
import time
import uuid
from datetime import UTC, datetime

import uvicorn
from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel
from sqlalchemy import Column, DateTime, Integer, String
from sqlalchemy.orm import DeclarativeBase, Session

from shopflow_common.admin import admin_router
from shopflow_common.db import make_engine, make_sessionmaker
from shopflow_common.faults import registry
from shopflow_common.logging_utils import metrics
from shopflow_common.observability import setup_observability

SERVICE_NAME = "payment-service"
logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


class Payment(Base):
    __tablename__ = "payments"
    id = Column(String(32), primary_key=True)
    order_id = Column(String(64), index=True)
    amount_cents = Column(Integer)
    status = Column(String(20), default="succeeded")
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

app = FastAPI(title="ShopFlow Payment Service")
app.include_router(admin_router)
setup_observability(app, SERVICE_NAME)


class ChargeRequest(BaseModel):
    order_id: str
    amount_cents: int


@app.get("/health")
def health():
    return {"status": "ok", "service": SERVICE_NAME, "active_faults": registry.active()}


@app.post("/payments/charge", status_code=201)
def charge(payload: ChargeRequest, db: Session = Depends(get_db)):
    """Simulate a payment processor call. FI-03 injects a 10s upstream timeout."""
    if registry.is_active("FI-03"):
        metrics.inc("payment_timeouts")
        logger.warning("payment upstream timeout: processor not responding (fault FI-03)",
                       extra={"event": "payment_timeout"})
        time.sleep(10)  # upstream processor hangs; callers typically time out first
    if payload.amount_cents <= 0:
        raise HTTPException(400, "amount must be positive")

    payment = Payment(id=uuid.uuid4().hex[:16], order_id=payload.order_id,
                      amount_cents=payload.amount_cents)
    db.add(payment)
    db.commit()
    metrics.inc("payment_charges")
    return {"payment_id": payment.id, "status": payment.status, "amount_cents": payment.amount_cents}


@app.get("/payments/{payment_id}")
def get_payment(payment_id: str, db: Session = Depends(get_db)):
    payment = db.get(Payment, payment_id)
    if not payment:
        raise HTTPException(404, "payment not found")
    return {"id": payment.id, "order_id": payment.order_id,
            "amount_cents": payment.amount_cents, "status": payment.status}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8003")))
