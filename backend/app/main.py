import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.db import init_db
from app.routers import health, incidents, investigations, remediations, webhooks

logging.basicConfig(level=get_settings().log_level)

app = FastAPI(title="SentinelOps", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # tighten for production
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health.router)
app.include_router(incidents.router)
app.include_router(investigations.router)
app.include_router(remediations.router)
app.include_router(webhooks.router)


@app.on_event("startup")
def startup() -> None:
    init_db()
