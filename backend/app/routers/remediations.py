from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app import models, schemas
from app.db import get_db
from app.services import audit

router = APIRouter(prefix="/api/v1", tags=["remediations"])


def _get_remediation_or_404(db: Session, remediation_id: str) -> models.RemediationProposal:
    rem = db.get(models.RemediationProposal, remediation_id)
    if not rem:
        raise HTTPException(404, "remediation proposal not found")
    return rem


@router.post("/remediations/{remediation_id}/approve",
             response_model=schemas.RemediationOut)
def approve_remediation(remediation_id: str, payload: schemas.ApprovalCreate,
                        db: Session = Depends(get_db)):
    """Record approval. MVP: records the decision only — no execution."""
    rem = _get_remediation_or_404(db, remediation_id)
    if rem.status != models.RemediationStatus.PROPOSED:
        raise HTTPException(409, f"remediation already {rem.status.value}")
    approval = models.ApprovalRecord(
        remediation_id=rem.id, user_id=payload.user_id,
        decision="approved", comments=payload.comments,
    )
    db.add(approval)
    rem.status = models.RemediationStatus.APPROVED
    if rem.investigation:
        rem.investigation.incident.status = models.IncidentStatus.APPROVED
    audit.record(db, "remediation.approved", actor=payload.user_id,
                 resource_type="remediation", resource_id=rem.id,
                 metadata={"comments": payload.comments})
    db.commit()
    db.refresh(rem)
    return rem


@router.post("/remediations/{remediation_id}/reject",
             response_model=schemas.RemediationOut)
def reject_remediation(remediation_id: str, payload: schemas.ApprovalCreate,
                       db: Session = Depends(get_db)):
    rem = _get_remediation_or_404(db, remediation_id)
    if rem.status != models.RemediationStatus.PROPOSED:
        raise HTTPException(409, f"remediation already {rem.status.value}")
    approval = models.ApprovalRecord(
        remediation_id=rem.id, user_id=payload.user_id,
        decision="rejected", comments=payload.comments,
    )
    db.add(approval)
    rem.status = models.RemediationStatus.REJECTED
    if rem.investigation:
        rem.investigation.incident.status = models.IncidentStatus.REJECTED
    audit.record(db, "remediation.rejected", actor=payload.user_id,
                 resource_type="remediation", resource_id=rem.id,
                 metadata={"comments": payload.comments})
    db.commit()
    db.refresh(rem)
    return rem
