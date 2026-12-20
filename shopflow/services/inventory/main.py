import logging
import os
import uuid
from datetime import UTC, datetime

import uvicorn
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from sqlalchemy import Column, DateTime, Integer, String
from sqlalchemy.orm import DeclarativeBase

from shopflow_common.admin import admin_router
from shopflow_common.db import make_engine, make_sessionmaker
from shopflow_common.faults import registry
from shopflow_common.logging_utils import metrics
from shopflow_common.observability import setup_observability

SERVICE_NAME = "inventory-service"
logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


class StockItem(Base):
    __tablename__ = "stock_items"
    sku = Column(String(64), primary_key=True)
    quantity = Column(Integer, default=0)
    reserved = Column(Integer, default=0)


class Reservation(Base):
    __tablename__ = "reservations"
    id = Column(String(32), primary_key=True)
    sku = Column(String(64), index=True)
    quantity = Column(Integer)
    order_id = Column(String(64))
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))


engine = make_engine(SERVICE_NAME)
Base.metadata.create_all(engine)
SessionLocal = make_sessionmaker(engine)

SEED_STOCK = {"SKU-001": 100, "SKU-002": 50, "SKU-003": 25}

app = FastAPI(title="ShopFlow Inventory Service")
app.include_router(admin_router)
setup_observability(app, SERVICE_NAME)


class ReserveRequest(BaseModel):
    sku: str
    quantity: int
    order_id: str


@app.on_event("startup")
def seed():
    with SessionLocal() as db:
        for sku, qty in SEED_STOCK.items():
            if not db.get(StockItem, sku):
                db.add(StockItem(sku=sku, quantity=qty))
        db.commit()


@app.get("/health")
def health():
    return {"status": "ok", "service": SERVICE_NAME, "active_faults": registry.active()}


@app.get("/inventory/stock")
def stock(sku: str | None = None):
    with SessionLocal() as db:
        if sku:
            item = db.get(StockItem, sku)
            if not item:
                raise HTTPException(404, f"unknown sku {sku}")
            return {"sku": item.sku, "quantity": item.quantity, "reserved": item.reserved}
        return {"items": [
            {"sku": i.sku, "quantity": i.quantity, "reserved": i.reserved}
            for i in db.query(StockItem).all()
        ]}


@app.post("/inventory/reserve", status_code=201)
def reserve(payload: ReserveRequest):
    """Reserve stock for an order. FI-08 makes the service fail."""
    if registry.is_active("FI-08"):
        metrics.inc("inventory_failures")
        logger.error("inventory service unavailable: unhandled exception in stock reservation "
                     "(fault FI-08)", extra={"event": "inventory_failure"})
        raise HTTPException(503, "inventory service unavailable (fault FI-08)")
    if payload.quantity <= 0:
        raise HTTPException(400, "quantity must be positive")

    with SessionLocal() as db:
        item = db.get(StockItem, payload.sku)
        if not item:
            raise HTTPException(404, f"unknown sku {payload.sku}")
        if item.quantity - item.reserved < payload.quantity:
            raise HTTPException(409, f"insufficient stock for {payload.sku}")
        item.reserved += payload.quantity
        reservation = Reservation(id=uuid.uuid4().hex[:16], sku=payload.sku,
                                  quantity=payload.quantity, order_id=payload.order_id)
        db.add(reservation)
        db.commit()
    metrics.inc("inventory_reservations")
    return {"reservation_id": reservation.id, "sku": payload.sku,
            "quantity": payload.quantity, "order_id": payload.order_id}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8004")))
