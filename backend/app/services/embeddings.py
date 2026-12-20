"""Embedding provider for investigation memory (pgvector-backed semantic search).

Providers:
- ``mock`` (default): deterministic hashing embedding — no API key needed,
  good enough for keyword-level similarity in dev/tests.
- ``openai``: OpenAI ``text-embedding-3-small`` via the embeddings REST API.

Embeddings are stored per incident in ``incident_embeddings``. On Postgres
the column is a real pgvector ``vector``; on SQLite it's JSON and similarity
is computed in Python — the API is identical either way.
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
from datetime import datetime, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models
from app.config import get_settings

logger = logging.getLogger(__name__)

_TOKEN = re.compile(r"[a-z0-9_]+")


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


def _mock_embed(text: str, dim: int) -> list[float]:
    """Deterministic hashed bag-of-words embedding, L2-normalized."""
    vec = [0.0] * dim
    for tok in _tokens(text):
        h = int(hashlib.sha256(tok.encode()).hexdigest(), 16)
        idx = h % dim
        vec[idx] += 1.0 + ((h >> 8) % 7) / 10.0  # small hash-weighted magnitude
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def embed_texts(texts: list[str]) -> list[list[float]]:
    """Embed a batch of texts with the configured provider."""
    s = get_settings()
    if not texts:
        return []
    if s.embedding_provider == "openai":
        return _openai_embed(texts, s)
    return [_mock_embed(t, s.embedding_dim) for t in texts]


def _openai_embed(texts: list[str], s) -> list[list[float]]:
    key = s.openai_embedding_api_key or s.openai_api_key
    if not key:
        logger.warning("embedding_provider=openai but no API key; using mock")
        return [_mock_embed(t, s.embedding_dim) for t in texts]
    resp = httpx.post(
        "https://api.openai.com/v1/embeddings",
        headers={"Authorization": f"Bearer {key}"},
        json={"model": s.embedding_model, "input": texts, "dimensions": s.embedding_dim},
        timeout=30,
    )
    resp.raise_for_status()
    data = sorted(resp.json()["data"], key=lambda d: d["index"])
    return [d["embedding"] for d in data]


def incident_text(incident: models.Incident) -> str:
    return " ".join(filter(None, [
        incident.title,
        incident.description,
        incident.affected_service,
        incident.error_category,
    ]))


def embed_incident(db: Session, incident: models.Incident) -> models.IncidentEmbedding | None:
    """Compute and upsert the embedding for an incident. Best-effort."""
    try:
        s = get_settings()
        vec = embed_texts([incident_text(incident)])[0]
        row = db.scalar(
            select(models.IncidentEmbedding)
            .where(models.IncidentEmbedding.incident_id == incident.id)
        )
        if row is None:
            row = models.IncidentEmbedding(incident_id=incident.id)
            db.add(row)
        row.embedding = vec
        row.model = f"{s.embedding_provider}:{s.embedding_model}"
        row.updated_at = datetime.now(timezone.utc)
        db.flush()
        return row
    except Exception:
        logger.exception("failed to embed incident %s", incident.id)
        return None


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def backfill(db: Session, limit: int | None = None) -> int:
    """Embed all incidents missing an embedding row. Returns count embedded."""
    stmt = select(models.Incident).outerjoin(
        models.IncidentEmbedding,
        models.IncidentEmbedding.incident_id == models.Incident.id,
    ).where(models.IncidentEmbedding.id.is_(None))
    if limit:
        stmt = stmt.limit(limit)
    incidents = db.scalars(stmt).all()
    texts = [incident_text(i) for i in incidents]
    vectors = embed_texts(texts)
    s = get_settings()
    for inc, vec in zip(incidents, vectors):
        db.add(models.IncidentEmbedding(
            incident_id=inc.id, embedding=vec,
            model=f"{s.embedding_provider}:{s.embedding_model}",
        ))
    db.commit()
    return len(incidents)


if __name__ == "__main__":
    # python -m app.services.embeddings  -> backfill all missing embeddings
    from app.db import SessionLocal

    session = SessionLocal()
    try:
        print(f"embedded {backfill(session)} incidents")
    finally:
        session.close()
