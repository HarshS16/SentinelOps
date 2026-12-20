import time

import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)
client.__enter__()


def _wait_for_investigation(investigation_id: str, timeout: float = 30.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = client.get(f"/api/v1/investigations/{investigation_id}").json()
        if data["status"] in ("completed", "failed"):
            return data
        time.sleep(0.2)
    pytest.fail("investigation did not finish in time")


def _create_incident(**overrides):
    payload = {
        "title": "Payment upstream timeouts",
        "description": "Checkout requests fail because payment-service upstream calls time out",
        "severity": "high",
        "affected_service": "payment-service",
        "error_category": "upstream_timeout",
    }
    payload.update(overrides)
    resp = client.post("/api/v1/incidents", json=payload)
    assert resp.status_code == 201
    return resp.json()


def test_similar_incidents_memory():
    # Incident A: fully investigated -> becomes known history
    a = _create_incident()
    inv = client.post(f"/api/v1/incidents/{a['id']}/investigations").json()
    detail = _wait_for_investigation(inv["id"])
    assert detail["status"] == "completed"

    # Incident B: same service + error category + keyword overlap -> should match A
    b = _create_incident(
        title="Payment service timeouts recurring",
        description="More payment upstream timeout errors during checkout",
    )
    resp = client.get(f"/api/v1/incidents/{b['id']}/similar")
    assert resp.status_code == 200
    results = resp.json()
    assert len(results) > 0
    assert any(r["incident_id"] == a["id"] for r in results)
    match = next(r for r in results if r["incident_id"] == a["id"])
    assert "same_affected_service" in match["match_reasons"]
    assert match["investigation_id"] == inv["id"]
    assert match["diagnosis"]

    # Incident C: unrelated service/category -> A should not surface as a match
    c = _create_incident(
        title="Inventory stock drift",
        description="Inventory counts diverge from warehouse records",
        affected_service="inventory-service",
        error_category="data_inconsistency",
    )
    resp = client.get(f"/api/v1/incidents/{c['id']}/similar")
    assert resp.status_code == 200
    assert all(r["incident_id"] != a["id"] for r in resp.json())

    # 404 on unknown incident
    assert client.get("/api/v1/incidents/nonexistent/similar").status_code == 404
