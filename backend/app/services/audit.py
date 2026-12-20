import logging
from typing import Any

from sqlalchemy.orm import Session

from app import models

logger = logging.getLogger(__name__)


def record(
    db: Session,
    action: str,
    *,
    actor: str = "system",
    resource_type: str | None = None,
    resource_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> models.AuditEvent:
    event = models.AuditEvent(
        actor=actor,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        metadata_json=metadata or {},
    )
    db.add(event)
    db.flush()
    logger.info("audit: %s %s/%s by %s", action, resource_type, resource_id, actor)
    return event
