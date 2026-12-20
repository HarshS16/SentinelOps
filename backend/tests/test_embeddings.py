"""Embedding service + vector-similarity memory tests."""

from app.services.embeddings import _mock_embed, cosine, embed_texts, incident_text


def test_mock_embed_deterministic_and_normalized():
    a = _mock_embed("payment timeout checkout", 256)
    b = _mock_embed("payment timeout checkout", 256)
    assert a == b
    assert len(a) == 256
    assert abs(sum(x * x for x in a) ** 0.5 - 1.0) < 1e-6


def test_cosine_similarity():
    related_a = embed_texts(["payment service upstream timeouts during checkout"])[0]
    related_b = embed_texts(["payment timeout errors failing checkout requests"])[0]
    unrelated = embed_texts(["inventory warehouse stock reconciliation drift"])[0]
    assert cosine(related_a, related_b) > cosine(related_a, unrelated)
    assert cosine(related_a, unrelated) < 0.2
    assert cosine([], related_a) == 0.0
    assert cosine(related_a, related_a[:100]) == 0.0  # dim mismatch


def test_incident_text_includes_key_fields():
    class FakeIncident:
        title = "Checkout failures"
        description = "payment timeouts"
        affected_service = "payment-service"
        error_category = "payment_timeout"
    text = incident_text(FakeIncident())
    assert "Checkout failures" in text
    assert "payment_timeout" in text
    assert "payment-service" in text
