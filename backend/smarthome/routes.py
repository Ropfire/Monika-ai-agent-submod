"""FastAPI router for /api/smarthome/* (protected by MONIKA_API_TOKEN middleware)."""
from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.smarthome.client import SmartHomeAccessDenied, SmartHomeError


class SmartHomeConfigRequest(BaseModel):
    enabled: Optional[bool] = None
    ha_url: Optional[str] = Field(default=None, max_length=256)
    ha_token: Optional[str] = Field(default=None, max_length=512)
    allow_cameras: Optional[bool] = None
    proactive_events_enabled: Optional[bool] = None


class SmartHomeApproveRequest(BaseModel):
    question_id: str = Field(..., min_length=4, max_length=64)
    scope: str = Field(default="session")  # once | session | always


class SmartHomeTestActionRequest(BaseModel):
    entity_id: str = Field(..., min_length=3, max_length=128)
    action: str = Field(default="toggle", max_length=64)
    execute: bool = False


def smarthome_router(service_provider: Callable[[], Any]) -> APIRouter:
    router = APIRouter(tags=["smarthome"])

    def _require_service():
        svc = service_provider()
        if svc is None:
            raise HTTPException(status_code=503, detail="SmartHomeService is not initialized")
        return svc

    @router.get("/api/smarthome/status")
    async def get_smarthome_status():
        svc = _require_service()
        return {"status": "ok", **svc.status()}

    @router.get("/api/smarthome/entities")
    async def get_smarthome_entities(domain: Optional[str] = None, include_denied: bool = True):
        svc = _require_service()
        items = svc.list_devices(domain=domain, include_denied=include_denied)
        return {"status": "ok", "count": len(items), "entities": items}

    @router.post("/api/smarthome/sync")
    async def sync_smarthome():
        svc = _require_service()
        res = await svc.sync_all()
        return {"status": "ok", **res, "smarthome": svc.status()}

    @router.post("/api/smarthome/config")
    async def update_smarthome_config(req: SmartHomeConfigRequest):
        svc = _require_service()
        try:
            updated = await svc.update_runtime_config(
                enabled=req.enabled,
                ha_url=req.ha_url,
                ha_token=req.ha_token,
                allow_cameras=req.allow_cameras,
                proactive_events_enabled=req.proactive_events_enabled,
                reconnect=True,
            )
            return {"status": "ok", "smarthome": updated}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/smarthome/approve")
    async def approve_permission_click(req: SmartHomeApproveRequest):
        svc = _require_service()
        try:
            res = svc.permission_gate.approve_by_click(req.question_id, scope=req.scope)
            return {"status": "ok", **res}
        except KeyError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=410, detail=str(exc)) from exc

    @router.post("/api/smarthome/test-action")
    async def test_smarthome_action(req: SmartHomeTestActionRequest):
        svc = _require_service()
        eid = req.entity_id.strip().lower()
        eval_res = svc.acl.evaluate(eid)
        if not req.execute:
            return {
                "status": "ok",
                "entity_id": eid,
                "allowed": bool(eval_res["control"]),
                "explain": svc.acl.explain(eid),
                "dry_run": True,
            }
        try:
            res = await svc.call_service(eid, req.action)
            return {"status": "ok", **res}
        except SmartHomeAccessDenied as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except SmartHomeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return router
