"""Investigation memory (FR-13): retrieve historically similar incidents.

Results are supporting context for investigations — never proof that a new
incident shares the same root cause (SRD 2.3 / FR-13).
"""

import re
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import models
from app.services import embeddings

_STOP = {
    "the", "a", "an", "is", "are", "was", "were", "to", "of", "in", "on",
    "for", "and", "or", "with", "by", "at", "from", "that", "this", "it",
    "as", "be", "been", "has", "have", "had", "not", "but", "all", "can",
}


def _tokens(text: str | None) -> set[str]:
    return {
        t for t in re.findall(r"[a-z0-9_]+", (text or "").lower())
        if t not in _STOP and len(t) > 2
    }


def _incident_tokens(incident: models.Incident) -> set[str]:
    return _tokens(f"{incident.title} {incident.description} {incident.error_category or ''}")


def _latest_completed_investigation(incident: models.Incident) -> models.Investigation | None:
    completed = [
        i for i in incident.investigations
        if i.status == models.InvestigationStatus.COMPLETED and i.diagnosis
    ]
    if not completed:
        return None
    return max(completed, key=lambda i: i.completed_at or i.created_at)


def find_similar_incidents(db: Session, incident: models.Incident,
                           limit: int = 5, min_score: int = 2) -> list[dict]:
    """Score past incidents by service, error category and keyword overlap.

    Only incidents with a completed investigation contribute strong matches;
    others are weak context and require a higher bar.
    """
    candidates = db.scalars(
        select(models.Incident)
        .where(models.Incident.id != incident.id)
        .options(
            selectinload(models.Incident.investigations)
            .selectinload(models.Investigation.hypotheses),
            selectinload(models.Incident.investigations)
            .selectinload(models.Investigation.remediations),
        )
    ).all()

    # vector-similarity signal (pgvector on Postgres, JSON+cosine elsewhere)
    query_vec = embeddings.embed_texts([embeddings.incident_text(incident)])[0]
    cand_ids = [c.id for c in candidates]
    emb_rows = db.scalars(
        select(models.IncidentEmbedding)
        .where(models.IncidentEmbedding.incident_id.in_(cand_ids))
    ).all() if cand_ids else []
    vec_by_incident = {r.incident_id: r.embedding for r in emb_rows}

    q_tokens = _incident_tokens(incident)
    scored: list[tuple[int, models.Incident, list[str], float]] = []

    for cand in candidates:
        score = 0
        reasons: list[str] = []

        if incident.affected_service != "unknown" and cand.affected_service == incident.affected_service:
            score += 3
            reasons.append("same_affected_service")
        if incident.error_category and cand.error_category == incident.error_category:
            score += 3
            reasons.append("same_error_category")

        overlap = q_tokens & _incident_tokens(cand)
        if overlap:
            score += min(len(overlap), 3)
            reasons.append(f"keyword_overlap:{len(overlap)}")

        inv = _latest_completed_investigation(cand)
        vec_sim = 0.0
        if inv is not None and cand.id in vec_by_incident:
            vec_sim = embeddings.cosine(query_vec, vec_by_incident[cand.id])
            reasons.append(f"vector_similarity:{vec_sim:.2f}")

        if inv is None:
            score = min(score, 1)  # no diagnosis -> weak context only
        elif score < min_score:
            continue

        if score >= min_score:
            # rule score dominates; vector similarity is a bounded boost (max +3)
            combined = score + round(vec_sim * 3)
            scored.append((combined, cand, reasons, vec_sim))

    scored.sort(key=lambda x: (x[0], x[3], x[1].created_at), reverse=True)

    results = []
    for score, cand, reasons, vec_sim in scored[:limit]:
        inv = _latest_completed_investigation(cand)
        top_hyp = None
        if inv and inv.hypotheses:
            top_hyp = max(inv.hypotheses, key=lambda h: h.confidence_score)
        rem = None
        if inv and inv.remediations:
            rem = inv.remediations[0]
        results.append({
            "incident_id": cand.id,
            "title": cand.title,
            "severity": cand.severity.value,
            "status": cand.status.value,
            "affected_service": cand.affected_service,
            "error_category": cand.error_category,
            "created_at": cand.created_at.isoformat() if isinstance(cand.created_at, datetime) else str(cand.created_at),
            "score": score,
            "vector_similarity": round(vec_sim, 4),
            "match_reasons": reasons,
            "investigation_id": inv.id if inv else None,
            "diagnosis": inv.diagnosis if inv else None,
            "top_hypothesis": top_hyp.description if top_hyp else None,
            "hypothesis_confidence": top_hyp.confidence_score if top_hyp else None,
            "remediation_title": rem.title if rem else None,
            "remediation_status": rem.status.value if rem else None,
        })
    return results
