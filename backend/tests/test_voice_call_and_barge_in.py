"""Tests for WS /ws/voice-call state machine, barge-in cancellation, wake-word & mas-inbox."""
from __future__ import annotations

import asyncio
import base64
import time

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.voice.router import voice_router
from backend.voice.service import VoiceService

FAKE_WAV = b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00" + b"\x00" * 100


def _stt_mock_factory(text: str = "привет моника"):
    transport = httpx.MockTransport(
        lambda req: httpx.Response(200, json={"text": text, "language": "ru"})
    )

    def factory(**kwargs):
        return httpx.AsyncClient(transport=transport, timeout=kwargs.get("timeout", 5.0))

    return factory


def test_ws_voice_call_requires_api_token_when_set(monkeypatch):
    monkeypatch.setenv("MONIKA_API_TOKEN", "secret-token-xyz")
    svc = VoiceService(stt_url="")
    app = FastAPI()
    app.include_router(voice_router(lambda: svc, agent_provider=lambda: None))

    with TestClient(app) as client:
        with pytest.raises(Exception):
            with client.websocket_connect("/ws/voice-call"):
                pass

        with client.websocket_connect("/ws/voice-call?token=secret-token-xyz") as ws:
            ready = ws.receive_json()
            assert ready["type"] == "ready"
            assert ready["state"] == "IDLE"


def test_ws_voice_call_audio_turn_and_barge_in(monkeypatch):
    monkeypatch.delenv("MONIKA_API_TOKEN", raising=False)

    class _SlowThenFastAgent:
        def __init__(self):
            self.calls = 0

        async def handle_message(self, message: str, location: str = "voice_call", context=None):
            self.calls += 1
            if "slow" in message:
                await asyncio.sleep(2.0)
                return {"response": "Старый ответ который не должен прийти", "expression": "1eua"}
            return {
                "response": "Слышу тебя отлично!",
                "expression": "2eub",
                "emotion": "happy",
                "segments": [{"expression": "2eub", "text": "Слышу тебя отлично!"}],
            }

    svc = VoiceService(
        stt_url="http://127.0.0.1:7870/v1/audio/transcriptions",
        silent_mode=True,
        http_client_factory=_stt_mock_factory("как дела"),
    )
    agent = _SlowThenFastAgent()
    app = FastAPI()
    app.include_router(voice_router(lambda: svc, agent_provider=lambda: agent))

    with TestClient(app) as client:
        with client.websocket_connect("/ws/voice-call") as ws:
            ready = ws.receive_json()
            assert ready["type"] == "ready"

            # 1. Start slow turn then immediately barge-in via interrupt
            ws.send_json({"type": "text", "text": "slow question"})
            st = ws.receive_json()
            assert st["type"] == "state" and st["state"] == "THINKING"
            ws.send_json({"type": "interrupt", "reason": "user_spoke"})
            interrupted = ws.receive_json()
            assert interrupted["type"] == "interrupted"
            assert interrupted["state"] == "LISTENING"

            # 2. Send audio turn
            ws.send_json({
                "type": "audio",
                "audio_base64": base64.b64encode(FAKE_WAV).decode("ascii"),
                "filename": "mic.wav",
            })
            seen = []
            for _ in range(10):
                msg = ws.receive_json()
                seen.append(msg)
                if msg.get("type") == "assistant_done":
                    break
            types_seen = [m["type"] for m in seen]
            assert "transcript" in types_seen
            assert "assistant_segment" in types_seen
            assert "assistant_done" in types_seen
            assert not any("Старый ответ" in str(m.get("text", "")) for m in seen)


def test_wake_word_and_mas_inbox_endpoints(tmp_path):
    state_file = tmp_path / "voice_state.json"
    svc = VoiceService(stt_url="", state_file=state_file, wake_word="моника")
    app = FastAPI()
    app.include_router(voice_router(lambda: svc))

    with TestClient(app) as client:
        assert client.get("/api/voice/wake-word").json()["wake_word"] == "моника"
        r = client.post("/api/voice/wake-word", json={"wake_word": "Солнышко"})
        assert r.status_code == 200
        assert r.json()["wake_word"] == "Солнышко"

        # Reload verifies persistence
        svc2 = VoiceService(stt_url="", state_file=state_file)
        assert svc2.wake_word == "Солнышко"

        # MAS inbox push & pop-once
        p1 = client.post(
            "/api/voice/mas-inbox",
            json={"user_text": "Привет", "reply": "Рада тебя слышать!", "emotion": "smile"},
        )
        assert p1.status_code == 200
        g1 = client.get("/api/voice/mas-inbox")
        assert len(g1.json()["items"]) == 1
        assert g1.json()["items"][0]["reply"] == "Рада тебя слышать!"
        g2 = client.get("/api/voice/mas-inbox")
        assert g2.json()["items"] == []
