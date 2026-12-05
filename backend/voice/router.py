"""FastAPI router for Monika Voice Subsystem (TTS, Silent Mode, STT)."""
from __future__ import annotations

import base64
import binascii
import json
from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query, Request, Response, WebSocket
from pydantic import BaseModel, ConfigDict, Field

from backend.voice.service import (
    VoiceInputError,
    VoiceService,
    VoiceSilentModeError,
    VoiceSynthesisError,
    VoiceUnavailableError,
)
from backend.voice.stt_cascade import STTProviderProfile
from backend.voice.voice_call import handle_voice_call_ws


class SilentModeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = Field(..., description="Enable or disable Silent Mode")


class SynthesizeVoiceRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000, description="Text to synthesize")
    reference_id: Optional[str] = Field(default=None, max_length=256)
    emotion: Optional[str] = Field(default="smile", max_length=64)
    force: bool = Field(default=False, description="Synthesize even when Silent Mode is enabled")


class TranscribeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    audio_base64: str = Field(..., min_length=1, description="Base64-encoded audio payload")
    filename: str = Field(default="audio.wav", max_length=128)
    language: str = Field(default="ru", max_length=16)


class WakeWordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wake_word: str = Field(..., min_length=1, max_length=64)


class MasInboxPushRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_text: str = Field(default="", max_length=4000)
    reply: str = Field(default="", max_length=8000)
    emotion: str = Field(default="smile", max_length=64)
    segments: List[Dict[str, Any]] = Field(default_factory=list)
    draft_only: bool = Field(default=False)


def _decode_audio_base64(raw_b64: str, max_bytes: int) -> bytes:
    cleaned = raw_b64.strip()
    if cleaned.startswith("data:"):
        comma = cleaned.find(",")
        if comma == -1:
            raise HTTPException(status_code=422, detail="Invalid data URI for audio_base64")
        cleaned = cleaned[comma + 1 :].strip()

    compact = "".join(cleaned.split())
    if not compact:
        raise HTTPException(status_code=400, detail="Audio payload is empty")

    # Reject oversized base64 before decoding into memory.
    max_b64_len = ((max_bytes + 2) // 3) * 4 + 4
    if len(compact) > max_b64_len:
        raise HTTPException(status_code=413, detail="Audio payload too large")

    try:
        decoded = base64.b64decode(compact, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=422, detail="Invalid base64 audio payload") from exc

    if not decoded:
        raise HTTPException(status_code=400, detail="Audio payload is empty")
    if len(decoded) > max_bytes:
        raise HTTPException(status_code=413, detail="Audio payload too large")
    return decoded


def voice_router(
    service_provider: Callable[[], Optional[VoiceService]],
    include_legacy_alias: bool = True,
    agent_provider: Optional[Callable[[], Any]] = None,
) -> APIRouter:
    """Create APIRouter exposing TTS, Silent Mode, and STT endpoints."""
    router = APIRouter(tags=["voice"])

    def _require_service() -> VoiceService:
        service = service_provider()
        if service is None:
            raise HTTPException(status_code=503, detail="Voice service is not initialized")
        return service

    @router.get("/api/voice/status")
    async def voice_status():
        service = _require_service()
        return await service.check_health()

    @router.post("/api/voice/silent")
    async def set_silent_mode(req: SilentModeRequest):
        service = _require_service()
        enabled = service.set_silent_mode(req.enabled)
        return {"status": "ok", "silent_mode": enabled}

    async def _handle_synthesize(req: SynthesizeVoiceRequest) -> Response:
        service = _require_service()
        try:
            result = await service.synthesize_with_meta(
                text=req.text,
                emotion=req.emotion,
                reference_id=req.reference_id,
                force=req.force,
            )
        except VoiceSilentModeError:
            return Response(
                status_code=204,
                headers={"X-Voice-Skipped": "silent_mode", "X-Voice-Silent-Mode": "true"},
            )
        except VoiceInputError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except VoiceUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except VoiceSynthesisError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        if result["skipped"]:
            return Response(
                status_code=204,
                headers={"X-Voice-Skipped": "silent_mode", "X-Voice-Silent-Mode": "true"},
            )

        return Response(
            content=result["audio"],
            media_type="audio/wav",
            headers={
                "X-Voice-Emotion": str(result["emotion"]),
                "X-Voice-Cached": "true" if result["cached"] else "false",
            },
        )

    @router.post("/api/voice/synthesize")
    async def synthesize_voice(req: SynthesizeVoiceRequest):
        return await _handle_synthesize(req)

    @router.get("/api/voice/clip/{clip_id}")
    async def get_voice_clip(clip_id: str, timeout: float = Query(default=120.0, ge=1.0, le=240.0)):
        """Return a batch-prefetched WAV clip (waiting on its asyncio.Event if still generating)."""
        service = _require_service()
        audio, err = await service.get_batch_clip(clip_id, wait_timeout=timeout)
        if err == "not_found":
            raise HTTPException(status_code=404, detail="Voice clip not found or expired")
        if audio is None:
            raise HTTPException(status_code=502, detail=err or "Voice clip synthesis failed")
        return Response(
            content=audio,
            media_type="audio/wav",
            headers={"X-Voice-Batch-Clip": "true"},
        )

    @router.get("/api/voice/batch/status")
    async def get_voice_batch_status(
        ids: str = Query(..., min_length=1, max_length=2048),
        wait: float = Query(default=0.0, ge=0.0, le=15.0),
    ):
        """Return aggregated batch TTS progress for comma-separated clip IDs."""
        service = _require_service()
        clip_ids = [part.strip() for part in ids.split(",") if part.strip()][:32]
        return await service.get_batch_status(clip_ids, wait_timeout=wait)

    if include_legacy_alias:
        @router.post("/api/synthesize_voice")
        async def synthesize_voice_legacy(req: SynthesizeVoiceRequest):
            return await _handle_synthesize(req)

    @router.post("/api/voice/transcribe")
    async def transcribe_voice(
        request: Request,
        filename: str = Query(default="audio.wav", max_length=128),
        language: str = Query(default="ru", max_length=16),
    ):
        """
        Transcribe speech to text without requiring python-multipart.

        Accepts either:
        - JSON body: {"audio_base64": "...", "filename": "audio.wav", "language": "ru"}
        - Raw audio bytes with Content-Type audio/* or application/octet-stream.
        """
        service = _require_service()
        content_type = (request.headers.get("content-type") or "").lower()
        is_raw_audio = content_type.startswith("audio/") or content_type.startswith(
            "application/octet-stream"
        )
        max_body_bytes = (
            service.max_stt_bytes
            if is_raw_audio
            else ((service.max_stt_bytes + 2) // 3) * 4 + 16_384
        )

        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > max_body_bytes:
                raise HTTPException(status_code=413, detail="Audio request too large")

        if not raw:
            raise HTTPException(status_code=400, detail="Empty request body")

        if is_raw_audio:
            audio_bytes = bytes(raw)
            req_filename = filename
            req_language = language
        else:
            try:
                parsed = json.loads(bytes(raw).decode("utf-8"))
            except (UnicodeDecodeError, ValueError) as exc:
                raise HTTPException(status_code=422, detail="Invalid JSON body") from exc
            try:
                req_model = TranscribeRequest.model_validate(parsed)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail="Invalid transcription payload") from exc

            audio_bytes = _decode_audio_base64(req_model.audio_base64, service.max_stt_bytes)
            req_filename = req_model.filename
            req_language = req_model.language

        try:
            return await service.transcribe(
                audio_bytes=audio_bytes,
                filename=req_filename,
                language=req_language,
            )
        except VoiceInputError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except VoiceUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @router.get("/api/voice/stt-providers")
    async def list_stt_providers():
        service = _require_service()
        return {
            "providers": service.stt_cascade.list_providers(mask_secrets=True),
            "active_backend": service.detect_stt_backend(),
        }

    @router.post("/api/voice/stt-providers")
    async def upsert_stt_provider(profile: STTProviderProfile):
        service = _require_service()
        saved = service.stt_cascade.upsert_provider(profile)
        return {
            "ok": True,
            "provider": saved,
            "providers": service.stt_cascade.list_providers(mask_secrets=True),
        }

    @router.delete("/api/voice/stt-providers/{provider_id}")
    async def delete_stt_provider(provider_id: str):
        service = _require_service()
        deleted = service.stt_cascade.delete_provider(provider_id)
        if not deleted:
            raise HTTPException(status_code=404, detail=f"STT provider '{provider_id}' not found")
        return {
            "ok": True,
            "deleted": provider_id,
            "providers": service.stt_cascade.list_providers(mask_secrets=True),
        }

    @router.get("/api/voice/wake-word")
    async def get_wake_word():
        service = _require_service()
        return {"wake_word": service.wake_word}

    @router.post("/api/voice/wake-word")
    async def set_wake_word(req: WakeWordRequest):
        service = _require_service()
        updated = service.set_wake_word(req.wake_word)
        return {"ok": True, "wake_word": updated}

    @router.post("/api/voice/mas-inbox")
    async def push_mas_inbox(req: MasInboxPushRequest):
        if not req.reply.strip() and not (req.draft_only and req.user_text.strip()):
            raise HTTPException(status_code=422, detail="Either reply or draft_only user_text is required")
        service = _require_service()
        entry = service.enqueue_mas_inbox(req.model_dump())
        return {"ok": True, "entry": entry}

    @router.get("/api/voice/mas-inbox")
    async def pop_mas_inbox():
        service = _require_service()
        return {"items": service.pop_mas_inbox()}

    @router.websocket("/ws/voice-call")
    async def ws_voice_call(ws: WebSocket):
        await handle_voice_call_ws(
            ws,
            service_provider(),
            agent_provider or (lambda: None),
        )

    return router
