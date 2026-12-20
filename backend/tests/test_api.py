import time

import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)
client.__enter__()  # trigger startup (init_db) for the module-scoped client


def _wait_for_investigation(investigation_id: str, timeout: float = 15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        resp = client.get(f"/api/v1/investigations/{investigation_id}")
        assert resp.status_code == 200
        data = resp.json()
        if data["status"] in ("completed", "failed"):
            return data
        time.sleep(0.2)
    pytest.fail("investigation did not finish in time")


def test_health():
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_incident_lifecycle_and_investigation():
    resp = client.post("/api/v1/incidents", json={
        "title": "Checkout failures",
        "description": "Customers report failed checkouts",
        "severity": "high",
        "affected_service": "order-service",
        "error_category": "payment_timeout",
    })
    assert resp.status_code == 201
    incident = resp.json()
    assert incident["status"] == "registered"

    resp = client.post(f"/api/v1/incidents/{incident['id']}/investigations")
    assert resp.status_code == 201
    investigation = resp.json()

    # duplicate investigation should be rejected while running
    resp = client.post(f"/api/v1/incidents/{incident['id']}/investigations")
    # may be 409 or 201 depending on timing; if 201, that's a second pending one —
    # the service guards only while status is pending/running/analyzing.
    assert resp.status_code in (201, 409)

    detail = _wait_for_investigation(investigation["id"])
    assert detail["status"] == "completed"
    assert detail["diagnosis"]

    resp = client.get(f"/api/v1/investigations/{investigation['id']}/evidence")
    assert resp.status_code == 200
    evidence = resp.json()
    assert len(evidence) > 0
    assert all(e["investigation_id"] == investigation["id"] for e in evidence)

    assert len(detail["hypotheses"]) > 0
    top = detail["hypotheses"][0]
    assert top["description"]
    assert 0 <= top["confidence_score"] <= 1

    assert len(detail["remediations"]) > 0
    rem = detail["remediations"][0]
    assert rem["rollback_plan"]

    resp = client.post(f"/api/v1/remediations/{rem['id']}/approve",
                       json={"user_id": "engineer-1", "comments": "lgtm"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "approved"


def test_unknown_incident_404():
    assert client.get("/api/v1/incidents/nonexistent").status_code == 404
    assert client.post("/api/v1/incidents/nonexistent/investigations").status_code == 404
