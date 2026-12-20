import hashlib
import hmac

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models, schemas
from app.config import get_settings
from app.db import get_db
from app.services import audit, investigation as investigation_service

router = APIRouter(prefix="/api/v1/webhooks", tags=["webhooks"])


def _verify_signature(body: bytes, signature: str | None) -> None:
    secret = get_settings().webhook_secret
    if not signature:
        raise HTTPException(401, "missing X-Sentinel-Signature header")
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature.removeprefix("sha256=")):
        raise HTTPException(401, "invalid webhook signature")


@router.post("/alerts", response_model=schemas.IncidentOut, status_code=201)
async def receive_alert(
    payload: schemas.AlertWebhook,
    db: Session = Depends(get_db),
    x_sentinel_signature: str | None = Header(default=None),
):
    """Receive an incident alert from a monitoring system.

    Authenticates via HMAC-SHA256 signature of the raw body using
    WEBHOOK_SECRET. Deduplicates on alert_metadata.dedup_key or a hash of
    the alert payload to avoid uncontrolled duplicate investigations.
    """
    raw = payload.model_dump_json().encode()
    _verify_signature(raw, x_sentinel_signature)

    dedup_key = payload.dedup_key or hashlib.sha256(raw).hexdigest()[:16]
    existing = db.scalar(
        select(models.Incident).where(
            models.Incident.alert_metadata["dedup_key"].as_string() == dedup_key
        ).limit(1)
    )
    if existing:
        return existing

    incident = models.Incident(
        title=payload.title,
        description=payload.description,
        severity=models.Severity(payload.severity if payload.severity in
                                 {s.value for s in models.Severity} else "medium"),
        source=payload.source,
        affected_service=payload.affected_service,
        error_category=payload.error_category,
        alert_metadata={**payload.alert_metadata, "dedup_key": dedup_key},
        started_at=payload.started_at,
        status=models.IncidentStatus.REGISTERED,
    )
    db.add(incident)
    db.flush()
    audit.record(db, "incident.created", actor=payload.source, resource_type="incident",
                 resource_id=incident.id, metadata={"via": "webhook"})
    db.commit()
    db.refresh(incident)

    # Auto-start an investigation for webhook alerts (FR-03)
    inv = models.Investigation(incident_id=incident.id, status=models.InvestigationStatus.PENDING)
    db.add(inv)
    db.flush()
    audit.record(db, "investigation.requested", resource_type="investigation",
                 resource_id=inv.id, metadata={"incident_id": incident.id, "via": "webhook"})
    db.commit()
    investigation_service.start_investigation_background(inv.id)

    return incident
