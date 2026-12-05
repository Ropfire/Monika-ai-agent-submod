"""Tests for 3-tier STT Cascade, dynamic provider JSON CRUD, and GigaAM HTTP server."""
from __future__ import annotations

import asyncio
import io
import json
import types
import wave

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.voice.router import voice_router
from backend.voice.service import VoiceService
from backend.voice.stt_cascade import STTCascade, STTProviderProfile
from scripts.gigaam_stt_server import create_gigaam_app


def _make_wav_16k(seconds: float = 0.25) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x10\x00" * int(16000 * seconds))
    return buf.getvalue()


FAKE_WAV = _make_wav_16k()


def _mock_client_factory(handler):
    transport = httpx.MockTransport(handler)

    def factory(**kwargs):
        return httpx.AsyncClient(transport=transport, timeout=kwargs.get("timeout", 5.0))

    return factory


def test_salute_oauth_token_cache_and_cascade_failover():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        url = str(request.url)
        if "ngw.devices.sberbank.ru" in url:
            return httpx.Response(200, json={"access_token": "salute-tok-1", "expires_at": 9999999999000})
        if "smartspeech.sber.ru" in url:
            assert request.headers.get("authorization") == "Bearer salute-tok-1"
            # Verify 44-byte RIFF header stripped to raw PCM16
            assert not request.content.startswith(b"RIFF")
            return httpx.Response(200, json={"result": ["Привет, Моника!"]})
        return httpx.Response(500)

    cascade = STTCascade(
        salute_auth_key="base64-auth",
        pc_stt_url="http://192.168.0.9:7870/v1/audio/transcriptions",
        server_stt_url="http://192.168.0.40:7870/v1/audio/transcriptions",
        http_client_factory=_mock_client_factory(handler),
        allow_env_override=False,
    )

    async def run():
        r1 = await cascade.transcribe(FAKE_WAV, "mic.wav", "ru")
        assert r1["text"] == "Привет, Моника!"
        assert r1["backend"] == "salute"
        assert r1["tier"] == "salute_speech"
        # Second call reuses cached OAuth token (no second oauth hit)
        r2 = await cascade.transcribe(FAKE_WAV, "mic.wav", "ru")
        assert r2["text"] == "Привет, Моника!"
        oauth_hits = [c for c in calls if "oauth" in c]
        assert len(oauth_hits) == 1

    asyncio.run(run())


def test_cascade_falls_back_from_salute_and_pc_to_server():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        calls.append(url)
        if "ngw.devices.sberbank.ru" in url:
            return httpx.Response(503, text="salute down")
        if "192.168.0.9:7870" in url:
            raise httpx.ConnectTimeout("pc sleeping")
        if "192.168.0.40:7870" in url:
            return httpx.Response(200, json={"text": "Серверный распознаватель", "language": "ru"})
        return httpx.Response(404)

    cascade = STTCascade(
        salute_auth_key="base64-auth",
        pc_stt_url="http://192.168.0.9:7870/v1/audio/transcriptions",
        server_stt_url="http://192.168.0.40:7870/v1/audio/transcriptions",
        http_client_factory=_mock_client_factory(handler),
        allow_env_override=False,
    )

    async def run():
        res = await cascade.transcribe(FAKE_WAV, "mic.wav", "ru")
        assert res["text"] == "Серверный распознаватель"
        assert res["tier"] == "server_gigaam"
        assert len(res["fallbacks_tried"]) == 2
        assert "salute_speech" in res["fallbacks_tried"][0]
        assert "pc_gigaam" in res["fallbacks_tried"][1]

    asyncio.run(run())


def test_dynamic_stt_providers_crud_and_secret_masking(tmp_path):
    prov_file = tmp_path / "stt_providers.json"
    svc = VoiceService(
        stt_url="",
        stt_providers_file=prov_file,
        stt_pc_url="http://192.168.0.9:7870/v1/audio/transcriptions",
    )
    app = FastAPI()
    app.include_router(voice_router(lambda: svc))

    with TestClient(app) as client:
        r0 = client.get("/api/voice/stt-providers")
        assert r0.status_code == 200
        assert any(p["id"] == "pc_gigaam" for p in r0.json()["providers"])

        # Add custom provider with secret
        r1 = client.post(
            "/api/voice/stt-providers",
            json={
                "id": "custom_groq",
                "name": "Groq Whisper",
                "kind": "openai_http",
                "endpoint_url": "https://api.groq.com/openai/v1/audio/transcriptions",
                "model": "whisper-large-v3-turbo",
                "api_key": "gsk_super_secret_123456",
                "priority": 5,
                "enabled": True,
            },
        )
        assert r1.status_code == 200
        p = r1.json()["provider"]
        assert p["has_api_key"] is True
        assert "super_secret" not in p["api_key"]
        assert prov_file.exists()

        # Re-updating with masked api_key preserves real secret in file
        r2 = client.post(
            "/api/voice/stt-providers",
            json={
                "id": "custom_groq",
                "name": "Groq Whisper Renamed",
                "kind": "openai_http",
                "endpoint_url": "https://api.groq.com/openai/v1/audio/transcriptions",
                "model": "whisper-large-v3-turbo",
                "api_key": p["api_key"],
                "priority": 5,
                "enabled": True,
            },
        )
        assert r2.status_code == 200
        saved_raw = json.loads(prov_file.read_text(encoding="utf-8"))
        groq_raw = [x for x in saved_raw if x["id"] == "custom_groq"][0]
        assert groq_raw["api_key"] == "gsk_super_secret_123456"

        # Delete
        r3 = client.delete("/api/voice/stt-providers/custom_groq")
        assert r3.status_code == 200
        assert not any(x["id"] == "custom_groq" for x in r3.json()["providers"])


def test_gigaam_stt_server_endpoints():
    class _FakeStream:
        def __init__(self):
            self.samples = []
            self.result = types.SimpleNamespace(text="Привет от ГигаАМ")

        def accept_waveform(self, sr, samples):
            assert sr == 16000
            self.samples = samples

    class _FakeRecognizer:
        def create_stream(self):
            return _FakeStream()

        def decode_stream(self, stream):
            assert len(stream.samples) > 0

    app = create_gigaam_app(recognizer=_FakeRecognizer())
    with TestClient(app) as client:
        h = client.get("/v1/health")
        assert h.status_code == 200
        assert h.json()["status"] == "ok"

        r = client.post(
            "/v1/audio/transcriptions",
            files={"file": ("clip.wav", FAKE_WAV, "audio/wav")},
            data={"model": "gigaam-v2", "language": "ru"},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["text"] == "Привет от ГигаАМ"
        assert body["model"] == "gigaam-v2"
