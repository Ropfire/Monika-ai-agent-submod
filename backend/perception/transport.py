"""Strict, authenticated transport for one paired gaming PC. No screenshots."""
import hmac
import ipaddress
import os
from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field


class WindowSample(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(default="", max_length=512)
    process: Optional[str] = Field(default=None, max_length=128)
    pid: Optional[int] = Field(default=None, ge=0)


class MediaSample(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(default="", max_length=512)
    artist: str = Field(default="", max_length=256)


class SystemSample(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    cpu_percent: Optional[float] = Field(default=None, ge=0, le=100)
    memory_used_percent: Optional[float] = Field(default=None, ge=0, le=100)
    battery_percent: Optional[float] = Field(default=None, ge=0, le=100)
    on_ac_power: Optional[bool] = None


class ClientSample(BaseModel):
    model_config = ConfigDict(extra="forbid")
    window: Optional[WindowSample] = None
    media: Optional[MediaSample] = None
    system: SystemSample = Field(default_factory=SystemSample)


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


def telemetry_router(service_provider):
    router = APIRouter()

    async def read_validated_sample(request: Request) -> ClientSample:
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > 16384:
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

    @router.post("/api/perception/sample")
    async def receive(request: Request, authorization: Optional[str] = Header(default=None)):
        service = authorize(authorization)
        # Bound raw input before JSON parsing. Chunked requests are bounded too.
        sample = await read_validated_sample(request)
        record = await service.accept_snapshot(sample.model_dump())
        return {"accepted": True, "timestamp": record["timestamp"], "kind": record["kind"]}

    @router.post("/api/perception/client-heartbeat")
    async def receive_local_heartbeat(request: Request, authorization: Optional[str] = Header(default=None)):
        if not _is_direct_local_request(request):
            raise HTTPException(403, "Local telemetry only")
        service = authorize(authorization)
        sample = await read_validated_sample(request)
        record = await service.accept_snapshot(sample.model_dump())
        return {
            "accepted": True,
            "delivery": "direct_local",
            "timestamp": record["timestamp"],
            "kind": record["kind"],
        }

    @router.get("/api/perception/latest")
    async def latest(authorization: Optional[str] = Header(default=None)):
        service = authorize(authorization)
        return {"source": "gaming_pc", "latest": service.latest(),
                "prompt": service.prompt_block(), "fresh": bool(service.prompt_block())}

    return router
