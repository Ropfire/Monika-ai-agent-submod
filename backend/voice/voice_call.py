"""Bidirectional WebSocket Voice Call session with IDLE/LISTENING/THINKING/SPEAKING & Barge-In."""
from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
from typing import Any, Callable, Dict, Optional
import uuid

from fastapi import WebSocket, WebSocketDisconnect

from backend.api.deps import api_credentials_valid
from backend.security.action_log import log_action
from backend.voice.service import VoiceError, VoiceService

logger = logging.getLogger("monika.voice_call")


class VoiceCallSession:
    """State-machine managing a live voice call and cancellable turn generation on barge-in."""

    def __init__(
        self,
        ws: WebSocket,
        voice_service: VoiceService,
        agent_provider: Callable[[], Any],
    ) -> None:
        self.ws = ws
        self.voice_service = voice_service
        self.agent_provider = agent_provider
        self.state: str = "IDLE"
        self.active_speech_id: str = uuid.uuid4().hex[:12]
        self._turn_task: Optional[asyncio.Task] = None
        self._send_lock = asyncio.Lock()

    async def send_json(self, payload: Dict[str, Any]) -> None:
        async with self._send_lock:
            await self.ws.send_text(json.dumps(payload, ensure_ascii=False))

    async def interrupt(self, reason: str = "user_barge_in") -> str:
        """Cancel active LLM/TTS turn atomically and rotate active_speech_id."""
        old_id = self.active_speech_id
        self.active_speech_id = uuid.uuid4().hex[:12]
        task = self._turn_task
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass
        self._turn_task = None
        self.state = "LISTENING"
        await self.send_json({
            "type": "interrupted",
            "reason": reason,
            "cancelled_speech_id": old_id,
            "speech_id": self.active_speech_id,
            "state": self.state,
        })
        return self.active_speech_id

    async def _run_turn(
        self,
        *,
        speech_id: str,
        user_text: str,
        use_tools: bool = True,
        tts_enabled: bool = True,
    ) -> None:
        agent = self.agent_provider() if callable(self.agent_provider) else self.agent_provider
        if agent is None:
            await self.send_json({"type": "error", "detail": "AgentLoop unavailable", "speech_id": speech_id})
            self.state = "IDLE"
            return

        self.state = "THINKING"
        await self.send_json({"type": "state", "state": "THINKING", "speech_id": speech_id})

        try:
            res = await agent.handle_message(
                message=user_text,
                location="voice_call",
                context={"use_tools": use_tools},
            )
            if speech_id != self.active_speech_id:
                return

            segments = list((res or {}).get("segments") or [])
            if not segments and (res or {}).get("response"):
                segments = [{"expression": (res or {}).get("expression", "1eua"), "text": res["response"]}]

            if tts_enabled and not self.voice_service.silent_mode and segments:
                await self.voice_service.start_batch_prefetch(segments, mode="first_then_bg", force=False)

            if speech_id != self.active_speech_id:
                return

            self.state = "SPEAKING"
            await self.send_json({"type": "state", "state": "SPEAKING", "speech_id": speech_id})

            for idx, seg in enumerate(segments):
                if speech_id != self.active_speech_id:
                    return
                await self.send_json({
                    "type": "assistant_segment",
                    "speech_id": speech_id,
                    "index": idx,
                    "text": seg.get("text", ""),
                    "expression": seg.get("expression", "1eua"),
                    "audio_id": seg.get("audio_id"),
                })

            self.state = "IDLE"
            await self.send_json({
                "type": "assistant_done",
                "speech_id": speech_id,
                "state": "IDLE",
                "full_response": (res or {}).get("response", ""),
                "tools_used": (res or {}).get("tools_used", []),
            })
        except asyncio.CancelledError:
            logger.debug("VoiceCall turn cancelled (speech_id=%s)", speech_id)
            raise
        except Exception as exc:
            logger.warning("VoiceCall turn error: %s", exc)
            self.state = "IDLE"
            await self.send_json({"type": "error", "detail": str(exc), "speech_id": speech_id, "state": "IDLE"})


async def handle_voice_call_ws(
    ws: WebSocket,
    voice_service: Optional[VoiceService],
    agent_provider: Callable[[], Any],
) -> None:
    """FastAPI WebSocket handler for `/ws/voice-call`."""
    if not api_credentials_valid(
        ws.headers.get("authorization"),
        ws.cookies.get("monika_api_token"),
        ws.query_params.get("token"),
    ):
        log_action("ws", "voice_call.auth.denied", status="denied", actor="unknown")
        await ws.close(code=1008)
        return

    if voice_service is None:
        await ws.close(code=1013)
        return

    await ws.accept()
    session = VoiceCallSession(ws, voice_service, agent_provider)
    await session.send_json({
        "type": "ready",
        "state": session.state,
        "speech_id": session.active_speech_id,
        "wake_word": getattr(voice_service, "wake_word", "моника"),
        "silent_mode": voice_service.silent_mode,
    })

    try:
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except ValueError:
                await session.send_json({"type": "error", "detail": "Invalid JSON message"})
                continue

            mtype = str(msg.get("type") or "").strip().lower()
            if mtype == "interrupt":
                await session.interrupt(reason=str(msg.get("reason") or "user_barge_in"))
                continue

            if mtype == "ping":
                await session.send_json({"type": "pong", "state": session.state})
                continue

            user_text = ""
            if mtype == "audio":
                b64 = str(msg.get("audio_base64") or "").strip()
                if b64.startswith("data:") and "," in b64:
                    b64 = b64.split(",", 1)[1].strip()
                try:
                    audio_bytes = base64.b64decode("".join(b64.split()), validate=True)
                except (binascii.Error, ValueError):
                    await session.send_json({"type": "error", "detail": "Invalid audio_base64"})
                    continue

                filename = str(msg.get("filename") or "audio.wav")
                language = str(msg.get("language") or "ru")
                try:
                    tr = await voice_service.transcribe(audio_bytes=audio_bytes, filename=filename, language=language)
                except VoiceError as exc:
                    await session.send_json({"type": "error", "detail": str(exc)})
                    continue
                user_text = str(tr.get("text") or "").strip()
                await session.send_json({
                    "type": "transcript",
                    "text": user_text,
                    "tier": tr.get("tier") or tr.get("backend"),
                    "latency_ms": tr.get("latency_ms"),
                    "speech_id": session.active_speech_id,
                })
                if not user_text:
                    await session.send_json({"type": "state", "state": "IDLE"})
                    continue
            elif mtype == "text":
                user_text = str(msg.get("text") or "").strip()
                if not user_text:
                    continue
            else:
                await session.send_json({"type": "error", "detail": f"Unsupported message type: {mtype}"})
                continue

            # Cancel any previous uncompleted turn before starting the new turn
            if session._turn_task is not None and not session._turn_task.done():
                await session.interrupt(reason="new_utterance")

            speech_id = uuid.uuid4().hex[:12]
            session.active_speech_id = speech_id
            session._turn_task = asyncio.create_task(
                session._run_turn(
                    speech_id=speech_id,
                    user_text=user_text,
                    use_tools=bool(msg.get("use_tools", True)),
                    tts_enabled=bool(msg.get("tts_enabled", True)),
                )
            )
    except WebSocketDisconnect:
        if session._turn_task is not None and not session._turn_task.done():
            session._turn_task.cancel()
        logger.debug("VoiceCall WebSocket disconnected")
