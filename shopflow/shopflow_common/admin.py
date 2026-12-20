"""Shared admin endpoints: fault injection + health."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from shopflow_common.faults import FAULT_SPECS, registry
from shopflow_common.logging_utils import metrics

admin_router = APIRouter(prefix="/admin", tags=["admin"])

# Hooks called as hook(fault_id, enabled) after a fault toggle. Services use
# these to record correlated events (e.g., FI-07 registers a bad deployment).
FAULT_HOOKS: list = []


class FaultToggle(BaseModel):
    scenario: str  # FI-01..FI-08
    enabled: bool = True


@admin_router.get("/faults")
def list_faults():
    active = set(registry.active())
    return {
        "faults": [
            {"id": f.id, "name": f.name, "description": f.description, "active": f.id in active}
            for f in FAULT_SPECS
        ]
    }


@admin_router.post("/faults")
def toggle_fault(payload: FaultToggle):
    fid = payload.scenario.upper()
    if fid not in {f.id for f in FAULT_SPECS}:
        raise HTTPException(400, f"unknown scenario {payload.scenario}; expected FI-01..FI-08")
    (registry.enable if payload.enabled else registry.disable)(fid)
    metrics.inc(f"fault_toggle_{fid.lower()}")
    for hook in FAULT_HOOKS:
        try:
            hook(fid, payload.enabled)
        except Exception:
            pass
    return {"scenario": fid, "active": registry.is_active(fid)}


@admin_router.delete("/faults")
def clear_faults():
    registry.clear()
    return {"cleared": True}
