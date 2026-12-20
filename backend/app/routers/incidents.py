from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import models, schemas
from app.db import get_db
from app.services import audit, memory

router = APIRouter(prefix="/api/v1/incidents", tags=["incidents"])


@router.post("", response_model=schemas.IncidentOut, status_code=201)
def create_incident(payload: schemas.IncidentCreate, db: Session = Depends(get_db)):
    incident = models.Incident(
        title=payload.title,
        description=payload.description,
        severity=models.Severity(payload.severity),
        source=payload.source,
        affected_service=payload.affected_service,
        error_category=payload.error_category,
        alert_metadata=payload.alert_metadata,
        started_at=payload.started_at or datetime.now(UTC),
        status=models.IncidentStatus.REGISTERED,
    )
    db.add(incident)
    db.flush()
    audit.record(db, "incident.created", actor=payload.source, resource_type="incident",
                 resource_id=incident.id, metadata={"severity": payload.severity})
    db.commit()
    db.refresh(incident)
    return incident


@router.get("", response_model=schemas.IncidentListOut)
def list_incidents(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    service: str | None = None,
    severity: str | None = None,
    status: str | None = None,
    db: Session = Depends(get_db),
):
    stmt = select(models.Incident)
    count_stmt = select(func.count()).select_from(models.Incident)
    if service:
        stmt = stmt.where(models.Incident.affected_service == service)
        count_stmt = count_stmt.where(models.Incident.affected_service == service)
    if severity:
        stmt = stmt.where(models.Incident.severity == models.Severity(severity))
        count_stmt = count_stmt.where(models.Incident.severity == models.Severity(severity))
    if status:
        stmt = stmt.where(models.Incident.status == models.IncidentStatus(status))
        count_stmt = count_stmt.where(models.Incident.status == models.IncidentStatus(status))
    total = db.scalar(count_stmt) or 0
    items = db.scalars(
        stmt.order_by(models.Incident.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return schemas.IncidentListOut(items=items, total=total, page=page, page_size=page_size)


@router.get("/{incident_id}", response_model=schemas.IncidentOut)
def get_incident(incident_id: str, db: Session = Depends(get_db)):
    incident = db.get(models.Incident, incident_id)
    if not incident:
        raise HTTPException(404, "incident not found")
    return incident


@router.get("/{incident_id}/similar", response_model=list[schemas.SimilarIncidentOut])
def similar_incidents(incident_id: str, limit: int = Query(5, ge=1, le=20),
                      db: Session = Depends(get_db)):
    incident = db.get(models.Incident, incident_id)
    if not incident:
        raise HTTPException(404, "incident not found")
    return memory.find_similar_incidents(db, incident, limit=limit)


@router.patch("/{incident_id}", response_model=schemas.IncidentOut)
def update_incident(incident_id: str, payload: schemas.IncidentUpdate, db: Session = Depends(get_db)):
    incident = db.get(models.Incident, incident_id)
    if not incident:
        raise HTTPException(404, "incident not found")
    data = payload.model_dump(exclude_unset=True)
    if "severity" in data:
        data["severity"] = models.Severity(data["severity"])
    if "status" in data:
        data["status"] = models.IncidentStatus(data["status"])
        if data["status"] == models.IncidentStatus.RESOLVED:
            data["resolved_at"] = datetime.now(UTC)
    for key, value in data.items():
        setattr(incident, key, value)
    audit.record(db, "incident.updated", resource_type="incident", resource_id=incident.id,
                 metadata={"fields": list(data)})
    db.commit()
    db.refresh(incident)
    return incident
