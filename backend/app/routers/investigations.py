from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import models, schemas
from app.db import get_db
from app.services import audit, investigation as investigation_service

router = APIRouter(prefix="/api/v1", tags=["investigations"])


@router.post("/incidents/{incident_id}/investigations",
             response_model=schemas.InvestigationOut, status_code=201)
def start_investigation(incident_id: str, db: Session = Depends(get_db)):
    incident = db.get(models.Incident, incident_id)
    if not incident:
        raise HTTPException(404, "incident not found")

    # Prevent uncontrolled duplicate investigations (NFR-01)
    active = db.scalar(
        select(models.Investigation)
        .where(models.Investigation.incident_id == incident_id)
        .where(models.Investigation.status.in_([
            models.InvestigationStatus.PENDING,
            models.InvestigationStatus.RUNNING,
            models.InvestigationStatus.ANALYZING,
        ]))
        .limit(1)
    )
    if active:
        raise HTTPException(409, f"investigation {active.id} already in progress")

    inv = models.Investigation(incident_id=incident_id, status=models.InvestigationStatus.PENDING)
    db.add(inv)
    db.flush()
    audit.record(db, "investigation.requested", resource_type="investigation",
                 resource_id=inv.id, metadata={"incident_id": incident_id})
    incident.status = models.IncidentStatus.INVESTIGATING
    db.commit()
    db.refresh(inv)

    investigation_service.start_investigation_background(inv.id)
    return inv


def _get_investigation_or_404(db: Session, investigation_id: str) -> models.Investigation:
    inv = db.scalar(
        select(models.Investigation)
        .where(models.Investigation.id == investigation_id)
        .options(
            selectinload(models.Investigation.agent_executions),
            selectinload(models.Investigation.hypotheses),
            selectinload(models.Investigation.remediations),
        )
    )
    if not inv:
        raise HTTPException(404, "investigation not found")
    return inv


@router.get("/incidents/{incident_id}/investigations",
            response_model=list[schemas.InvestigationOut])
def list_incident_investigations(incident_id: str, db: Session = Depends(get_db)):
    incident = db.get(models.Incident, incident_id)
    if not incident:
        raise HTTPException(404, "incident not found")
    return db.scalars(
        select(models.Investigation)
        .where(models.Investigation.incident_id == incident_id)
        .order_by(models.Investigation.created_at.desc())
    ).all()


@router.get("/investigations/{investigation_id}", response_model=schemas.InvestigationDetailOut)
def get_investigation(investigation_id: str, db: Session = Depends(get_db)):
    return _get_investigation_or_404(db, investigation_id)


@router.get("/investigations/{investigation_id}/evidence",
            response_model=list[schemas.EvidenceOut])
def get_evidence(investigation_id: str, db: Session = Depends(get_db)):
    inv = _get_investigation_or_404(db, investigation_id)
    return inv.evidence


@router.get("/investigations/{investigation_id}/timeline")
def get_timeline(investigation_id: str, db: Session = Depends(get_db)):
    """Investigation events reconstructed from executions, status and audit log."""
    inv = _get_investigation_or_404(db, investigation_id)
    events = []
    if inv.created_at:
        events.append({"at": inv.created_at.isoformat(), "stage": "created", "detail": "Investigation queued"})
    if inv.started_at:
        events.append({"at": inv.started_at.isoformat(), "stage": "started", "detail": "Evidence collection began"})
    for ex in sorted(inv.agent_executions, key=lambda e: e.created_at or inv.created_at):
        events.append({
            "at": (ex.started_at or ex.created_at).isoformat(),
            "stage": ex.agent_name,
            "detail": f"{ex.status.value}" + (f": {ex.error_message}" if ex.error_message else ""),
        })
    if inv.completed_at:
        events.append({"at": inv.completed_at.isoformat(), "stage": "completed",
                       "detail": f"Investigation {inv.status.value}"})
    return {"investigation_id": inv.id, "events": events}


@router.get("/investigations/{investigation_id}/remediations",
            response_model=list[schemas.RemediationOut])
def get_remediations(investigation_id: str, db: Session = Depends(get_db)):
    inv = _get_investigation_or_404(db, investigation_id)
    return inv.remediations
