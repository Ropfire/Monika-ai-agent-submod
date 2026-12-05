"""Strict, authenticated transport for one paired gaming PC (metadata, UIA/OCR text, no raw pixels)."""
import hmac
import ipaddress
import os
from typing import List, Optional

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field


class WindowSample(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(default="", max_length=512)
    process: Optional[str] = Field(default=None, max_length=128)
    pid: Optional[int] = Field(default=None, ge=0)


class VisibleWindowSample(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(default="", max_length=256)
    process: Optional[str] = Field(default=None, max_length=128)
    monitor: Optional[int] = Field(default=None, ge=0, le=16)
    is_active: bool = False


class MediaSample(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(default="", max_length=512)
    artist: str = Field(default="", max_length=256)
    audible: Optional[bool] = None


class SystemSample(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    cpu_percent: Optional[float] = Field(default=None, ge=0, le=100)
    memory_used_percent: Optional[float] = Field(default=None, ge=0, le=100)
    battery_percent: Optional[float] = Field(default=None, ge=0, le=100)
    on_ac_power: Optional[bool] = None


class GpuSample(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    name: Optional[str] = Field(default=None, max_length=128)
    util_percent: Optional[float] = Field(default=None, ge=0, le=100)
    mem_used_mb: Optional[int] = Field(default=None, ge=0)
    mem_total_mb: Optional[int] = Field(default=None, ge=0)
    temp_c: Optional[float] = Field(default=None, ge=-20, le=150)


class UiaContextSample(BaseModel):
    model_config = ConfigDict(extra="forbid")
    browser_domain: Optional[str] = Field(default=None, max_length=256)
    browser_tab: Optional[str] = Field(default=None, max_length=256)
    ide_project: Optional[str] = Field(default=None, max_length=160)
    ide_file: Optional[str] = Field(default=None, max_length=200)
    active_panel_text: Optional[str] = Field(default=None, max_length=600)


class ClientSample(BaseModel):
    model_config = ConfigDict(extra="forbid")
    window: Optional[WindowSample] = None
    media: Optional[MediaSample] = None
    system: SystemSample = Field(default_factory=SystemSample)
    visible_windows: Optional[List[VisibleWindowSample]] = Field(default=None, max_length=16)
    idle_seconds: Optional[float] = Field(default=None, ge=0)
    gpu: Optional[GpuSample] = None
    steam_app_id: Optional[int] = Field(default=None, ge=0)
    steam_game_name: Optional[str] = Field(default=None, max_length=200)
    uia: Optional[UiaContextSample] = None
    ocr_text: Optional[str] = Field(default=None, max_length=800)
    os_presence: Optional[str] = Field(default=None, max_length=32)  # active|locked|suspended|display_off
    privacy_mode: Optional[bool] = None


def telemetry_credentials_valid(authorization: Optional[str]) -> bool:
    token = os.getenv("MONIKA_TELEMETRY_TOKEN", "")
    return len(token) >= 32 and hmac.compare_digest(
        (authorization or "").encode(), ("Bearer " + token).encode()
    )


def _is_direct_local_request(request: Request) -> bool:
    """Allow only direct loopback/private connections; proxies are not trusted here."""
    client = request.client
    if client is None or request.headers.get("x-forwarded-for") or request.headers.get("x-real-ip"):
        return False
    try:
        address = ipaddress.ip_address(client.host)
    except ValueError:
        return False
    return address.is_loopback or address.is_private or address.is_link_local


def telemetry_router(service_provider, vision_provider=None):
    router = APIRouter()

    async def read_validated_sample(request: Request, max_bytes: int = 16384) -> ClientSample:
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > max_bytes:
                raise HTTPException(413, "Telemetry sample too large")
        try:
            return ClientSample.model_validate_json(bytes(raw))
        except ValueError:
            raise HTTPException(422, "Invalid telemetry sample")

    def authorize(authorization):
        token = os.getenv("MONIKA_TELEMETRY_TOKEN", "")
        if len(token) < 32:
            raise HTTPException(503, "Client telemetry not paired")
        if not telemetry_credentials_valid(authorization):
            raise HTTPException(401, "Invalid telemetry credentials")
        service = service_provider()
        if service is None or service.source_mode != "client":
            raise HTTPException(409, "Client telemetry is disabled")
        return service

    def _build_directive(kind: str, request: Optional[Request] = None):
        if vision_provider is None:
            return None
        if request is not None:
            ua = (request.headers.get("user-agent") or "").lower()
            client_hdr = (request.headers.get("x-monika-client") or "").lower()
            # DDLC (MAS-MonikaAI) не читает vision_directive из client-heartbeat — не даём ему сбрасывать pending_request для pc_observer
            if "mas-monikaai" in ua and client_hdr != "pc_observer":
                return None
        analyzer = vision_provider() if callable(vision_provider) else vision_provider
        if analyzer is None or not hasattr(analyzer, "consume_directive"):
            return None
        return analyzer.consume_directive(activity_kind=kind)

    @router.post("/api/perception/sample")
    async def receive(request: Request, authorization: Optional[str] = Header(default=None)):
        service = authorize(authorization)
        # Bound raw input before JSON parsing. Chunked requests are bounded too.
        sample = await read_validated_sample(request)
        record = await service.accept_snapshot(sample.model_dump())
        resp = {"accepted": True, "timestamp": record["timestamp"], "kind": record["kind"]}
        directive = _build_directive(record.get("kind", "unknown"), request)
        if directive is not None:
            resp["vision_directive"] = directive
        return resp

    @router.post("/api/perception/client-heartbeat")
    async def receive_local_heartbeat(request: Request, authorization: Optional[str] = Header(default=None)):
        if not _is_direct_local_request(request):
            raise HTTPException(403, "Local telemetry only")
        service = authorize(authorization)
        sample = await read_validated_sample(request, max_bytes=32768)
        record = await service.accept_snapshot(sample.model_dump())
        resp = {
            "accepted": True,
            "delivery": "direct_local",
            "timestamp": record["timestamp"],
            "kind": record["kind"],
        }
        directive = _build_directive(record.get("kind", "unknown"), request)
        if directive is not None:
            resp["vision_directive"] = directive
        return resp

    @router.get("/api/perception/latest")
    async def latest(authorization: Optional[str] = Header(default=None)):
        service = authorize(authorization)
        return {
            "source": "gaming_pc",
            "latest": service.latest(),
            "prompt": service.prompt_block(),
            "fresh": bool(service.prompt_block()),
        }

    return router
