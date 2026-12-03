"""Unit tests for Phase 4 Voice Subsystem (VoiceService & voice_router)."""
from __future__ import annotations

import asyncio
import base64
import json
import sys
import types

import httpx
import pytest
from fastapi import FastAPI

from backend.config import AppConfig
from backend.voice.router import voice_router
from backend.voice.service import (
    VoiceInputError,
    VoiceService,
    VoiceSilentModeError,
    VoiceUnavailableError,
    format_fish_audio_text,
    load_sprite_emotion_map,
    resolve_emotion_tag,
    strip_mas_tags,
)

FAKE_WAV = b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00" + b"\x00" * 32


def _mock_client_factory(handler):
    transport = httpx.MockTransport(handler)

    def factory(**kwargs):
        return httpx.AsyncClient(transport=transport, timeout=kwargs.get("timeout", 10.0))

    return factory


def test_strip_mas_tags_removes_mas_control_and_think_tags():
    raw = (
        "<think>internal reasoning</think>"
        "[e:1ekbfa] Привет,   милый! [action:hug] "
        "[trigger:weather:rain] [topic:дождь за окном] [ask_input]"
    )
    assert strip_mas_tags(raw) == "Привет, милый!"

    # Preserve already-written native Fish Audio tags.
    native = "[whisper] Я рядом с тобой [e:1eua]"
    assert strip_mas_tags(native) == "[whisper] Я рядом с тобой"


def test_emotion_and_sprite_code_mapping_to_fish_tags():
    sprite_map = load_sprite_emotion_map()
    assert sprite_map.get("1ekbfa") == "blush"
    assert sprite_map.get("2eub") == "smile"

    assert resolve_emotion_tag("happy", sprite_map=sprite_map) == ("happy", "[excited]")
    assert resolve_emotion_tag("blush", sprite_map=sprite_map) == ("blush", "[whisper]")
    assert resolve_emotion_tag("worry", sprite_map=sprite_map) == ("worry", "[sigh]")
    assert resolve_emotion_tag("thinking", sprite_map=sprite_map) == ("thinking", "[thoughtful]")
    assert resolve_emotion_tag("surprised", sprite_map=sprite_map) == ("surprised", "[gasp]")
    assert resolve_emotion_tag("smile", sprite_map=sprite_map) == ("smile", "[warmly]")
    assert resolve_emotion_tag("laugh", sprite_map=sprite_map) == ("laugh", "[chuckle]")
    assert resolve_emotion_tag("neutral", sprite_map=sprite_map) == ("neutral", "")

    # MAS [e:code] passed either as emotion parameter or embedded inline in text.
    assert resolve_emotion_tag("[e:1ekbfa]", sprite_map=sprite_map) == ("blush", "[whisper]")
    assert resolve_emotion_tag("1ekbfa", sprite_map=sprite_map) == ("blush", "[whisper]")

    tagged, clean, norm_emotion, fish_tag = format_fish_audio_text(
        "[e:1ekbfa] Я так рада тебя видеть! [action:kiss]",
        emotion="smile",
        sprite_map=sprite_map,
    )
    assert clean == "Я так рада тебя видеть!"
    assert norm_emotion == "blush"
    assert fish_tag == "[whisper]"
    assert tagged == "[whisper] Я так рада тебя видеть!"


def test_tts_synthesis_payload_and_bounded_lru_cache():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        calls.append({"url": str(request.url), "body": body})
        return httpx.Response(200, content=FAKE_WAV + str(len(calls)).encode("ascii"))

    service = VoiceService(
        fish_audio_url="http://192.168.0.9:7860/v1/tts",
        reference_id="monika-ru-v1",
        max_cache_entries=2,
        http_client_factory=_mock_client_factory(handler),
    )

    async def run():
        audio1 = await service.synthesize("[e:1ekbfa] Привет! [topic:встреча]", emotion="smile")
        assert audio1.startswith(b"RIFF")
        assert len(calls) == 1
        assert calls[0]["body"]["text"] == "[whisper] Привет!"
        assert calls[0]["body"]["emotion"] == "blush"
        assert calls[0]["body"]["reference_id"] == "monika-ru-v1"
        assert "[e:" not in calls[0]["body"]["text"]
        assert "[topic:" not in calls[0]["body"]["text"]

        # Same clean_text + emotion + reference_id hits LRU cache without HTTP call.
        audio1_cached = await service.synthesize("Привет!", emotion="blush")
        assert audio1_cached == audio1
        assert len(calls) == 1
        assert service.cache_hits == 1
        assert service.cache_entries == 1

        # Add second entry (cache size reaches max=2).
        await service.synthesize("Вторая фраза", emotion="happy")
        assert len(calls) == 2
        assert service.cache_entries == 2

        # Touch first entry so "Вторая фраза" becomes LRU, then insert third entry.
        await service.synthesize("Привет!", emotion="blush")
        assert len(calls) == 2

        await service.synthesize("Третья фраза", emotion="worry")
        assert len(calls) == 3
        assert service.cache_entries == 2

        # First entry is still cached; second entry was evicted.
        await service.synthesize("Привет!", emotion="blush")
        assert len(calls) == 3
        await service.synthesize("Вторая фраза", emotion="happy")
        assert len(calls) == 4

    asyncio.run(run())


def test_silent_mode_skips_tts_unless_forced_and_persists_state(tmp_path):
    called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, content=FAKE_WAV)

    state_file = tmp_path / "voice_state.json"
    service = VoiceService(
        silent_mode=True,
        state_file=state_file,
        http_client_factory=_mock_client_factory(handler),
    )

    async def run():
        meta = await service.synthesize_with_meta("Привет, дорогой!", emotion="smile")
        assert meta["skipped"] is True
        assert meta["reason"] == "silent_mode"
        assert meta["audio"] is None
        assert called is False

        with pytest.raises(VoiceSilentModeError):
            await service.synthesize("Привет, дорогой!")
        assert called is False

        # force=True bypasses Silent Mode.
        forced = await service.synthesize("Привет, дорогой!", force=True)
        assert forced == FAKE_WAV
        assert called is True

    asyncio.run(run())

    # Persisted toggle survives re-instantiation.
    assert service.toggle_silent_mode() is False
    reloaded = VoiceService(silent_mode=True, state_file=state_file)
    assert reloaded.silent_mode is False
    reloaded.set_silent_mode(True)
    reloaded2 = VoiceService(silent_mode=False, state_file=state_file)
    assert reloaded2.silent_mode is True


def test_voice_router_status_silent_and_synthesize_endpoints():
    tts_state = {"online": True}

    def handler(request: httpx.Request) -> httpx.Response:
        if not tts_state["online"]:
            raise httpx.ConnectError("connection refused", request=request)
        if request.url.path == "/v1/health":
            return httpx.Response(200, json={"status": "ok"})
        if request.url.path == "/v1/tts":
            return httpx.Response(200, content=FAKE_WAV)
        return httpx.Response(404)

    service = VoiceService(
        fish_audio_url="http://192.168.0.9:7860/v1/tts",
        stt_url="",
        http_client_factory=_mock_client_factory(handler),
    )
    app = FastAPI()
    app.include_router(voice_router(lambda: service))

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            st = await client.get("/api/voice/status")
            assert st.status_code == 200
            data = st.json()
            assert data["silent_mode"] is False
            assert data["tts_url"] == "http://192.168.0.9:7860/v1/tts"
            assert data["tts_available"] is True
            assert "stt_backend" in data
            assert data["cache_entries"] == 0

            # Toggle Silent Mode ON.
            sil = await client.post("/api/voice/silent", json={"enabled": True})
            assert sil.status_code == 200
            assert sil.json()["silent_mode"] is True

            # Synthesis skipped cleanly with 204 in Silent Mode.
            r_skip = await client.post("/api/voice/synthesize", json={"text": "Привет!"})
            assert r_skip.status_code == 204
            assert r_skip.headers.get("x-voice-skipped") == "silent_mode"

            # force=True synthesizes even in Silent Mode.
            r_force = await client.post(
                "/api/voice/synthesize",
                json={"text": "[e:1hua] Ура!", "force": True},
            )
            assert r_force.status_code == 200
            assert r_force.headers["content-type"].startswith("audio/wav")
            assert r_force.content == FAKE_WAV
            assert r_force.headers.get("x-voice-cached") == "false"

            # Legacy /api/synthesize_voice alias stays compatible and hits cache.
            await client.post("/api/voice/silent", json={"enabled": False})
            r_legacy = await client.post(
                "/api/synthesize_voice",
                json={"text": "Ура!", "emotion": "happy"},
            )
            assert r_legacy.status_code == 200
            assert r_legacy.content == FAKE_WAV
            assert r_legacy.headers.get("x-voice-cached") == "true"

            # Only MAS tags -> 400.
            r_empty = await client.post("/api/voice/synthesize", json={"text": "[e:1eua][action:hug]"})
            assert r_empty.status_code == 400

            # Unreachable TTS -> 503 and status reports tts_available=False.
            tts_state["online"] = False
            r_down = await client.post("/api/voice/synthesize", json={"text": "Новый текст"})
            assert r_down.status_code == 503
            st_down = await client.get("/api/voice/status")
            assert st_down.json()["tts_available"] is False

    asyncio.run(run())


def test_stt_unavailable_raises_typed_error_and_http_503(monkeypatch):
    monkeypatch.delenv("MONIKA_STT_URL", raising=False)
    monkeypatch.setattr(VoiceService, "_has_faster_whisper", staticmethod(lambda: False))

    service = VoiceService(stt_url="")
    app = FastAPI()
    app.include_router(voice_router(lambda: service))

    async def run():
        assert service.detect_stt_backend() == "unavailable"
        with pytest.raises(VoiceUnavailableError):
            await service.transcribe(FAKE_WAV)

        with pytest.raises(VoiceInputError):
            await service.transcribe(b"")

        b64 = base64.b64encode(FAKE_WAV).decode("ascii")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/voice/transcribe",
                json={"audio_base64": b64, "filename": "clip.wav", "language": "ru"},
            )
            assert resp.status_code == 503

    asyncio.run(run())


def test_stt_http_whisper_adapter_base64_and_raw_audio(monkeypatch):
    captured = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(
            {
                "url": str(request.url),
                "auth": request.headers.get("authorization"),
                "content_type": request.headers.get("content-type"),
                "body_len": len(request.content),
            }
        )
        return httpx.Response(200, json={"text": "Привет, Моника!", "language": "ru"})

    monkeypatch.setenv("MONIKA_STT_URL", "http://127.0.0.1:8000/v1/audio/transcriptions")
    monkeypatch.setenv("MONIKA_STT_API_KEY", "stt-secret-key")
    service = VoiceService(max_stt_bytes=2048, http_client_factory=_mock_client_factory(handler))
    app = FastAPI()
    app.include_router(voice_router(lambda: service))

    async def run():
        assert service.detect_stt_backend() == "http"
        b64 = "data:audio/wav;base64," + base64.b64encode(FAKE_WAV).decode("ascii")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            # 1. JSON base64 input (no python-multipart required).
            r1 = await client.post(
                "/api/voice/transcribe",
                json={"audio_base64": b64, "filename": "../voice.wav", "language": "ru"},
            )
            assert r1.status_code == 200
            assert r1.json()["text"] == "Привет, Моника!"
            assert r1.json()["backend"] == "http"
            assert captured[-1]["url"] == "http://127.0.0.1:8000/v1/audio/transcriptions"
            assert captured[-1]["auth"] == "Bearer stt-secret-key"

            # 2. Raw audio/wav input (also no python-multipart required).
            r2 = await client.post(
                "/api/voice/transcribe?filename=mic.wav&language=ru",
                content=FAKE_WAV,
                headers={"Content-Type": "audio/wav"},
            )
            assert r2.status_code == 200
            assert r2.json()["text"] == "Привет, Моника!"

            # 3. Malformed base64 -> 422.
            r_bad = await client.post(
                "/api/voice/transcribe",
                json={"audio_base64": "!!!not-base64!!!"},
            )
            assert r_bad.status_code == 422

            # 4. Oversized audio -> 413.
            huge_b64 = base64.b64encode(b"x" * 3000).decode("ascii")
            r_big = await client.post(
                "/api/voice/transcribe",
                json={"audio_base64": huge_b64},
            )
            assert r_big.status_code == 413

    asyncio.run(run())


def test_stt_local_faster_whisper_adapter(monkeypatch):
    monkeypatch.delenv("MONIKA_STT_URL", raising=False)

    fake_module = types.ModuleType("faster_whisper")

    class _FakeSeg:
        def __init__(self, text):
            self.text = text

    class _FakeInfo:
        language = "ru"

    class _FakeWhisperModel:
        def __init__(self, size, device="auto"):
            self.size = size
            self.device = device

        def transcribe(self, stream, language="ru"):
            assert stream.read() == FAKE_WAV
            return [_FakeSeg("Тестовая "), _FakeSeg("расшифровка")], _FakeInfo()

    fake_module.WhisperModel = _FakeWhisperModel
    monkeypatch.setitem(sys.modules, "faster_whisper", fake_module)
    monkeypatch.setattr(VoiceService, "_has_faster_whisper", staticmethod(lambda: True))

    service = VoiceService(stt_url="")

    async def run():
        assert service.detect_stt_backend() == "faster-whisper"
        res = await service.transcribe(FAKE_WAV, language="ru")
        assert res["text"] == "Тестовая расшифровка"
        assert res["language"] == "ru"
        assert res["backend"] == "faster-whisper"

    asyncio.run(run())


def test_voice_from_config_and_health_fallback(monkeypatch):
    monkeypatch.setenv("FISH_AUDIO_URL", "http://192.168.0.9:7860/v1/tts")
    monkeypatch.setenv("FISH_AUDIO_REFERENCE_ID", "monika-ref")
    monkeypatch.setenv("MONIKA_VOICE_SILENT_MODE", "true")

    cfg = AppConfig()
    svc = VoiceService.from_config(cfg)
    assert svc.fish_audio_url == "http://192.168.0.9:7860/v1/tts"
    assert svc.default_reference_id == "monika-ref"
    assert svc.silent_mode is True

    # /v1/health returns 404 -> falls back to / returning 200.
    def fallback_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/health":
            return httpx.Response(404)
        if request.url.path == "/":
            return httpx.Response(200, text="OK")
        return httpx.Response(500)

    svc._http_client_factory = _mock_client_factory(fallback_handler)

    async def run():
        health = await svc.check_health()
        assert health["tts_available"] is True
        assert health["silent_mode"] is True

    asyncio.run(run())
