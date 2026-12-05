"""Tests for Telegram incoming voice/audio handling and optional sendVoice reply."""
from __future__ import annotations

import asyncio
import json

import httpx

import backend.bridges.telegram_bot as tg_mod
from backend.bridges.telegram_bot import TelegramBridge


def test_telegram_incoming_voice_transcribed_and_replied_with_voice(monkeypatch):
    api_calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/getFile"):
            return httpx.Response(200, json={"ok": True, "result": {"file_path": "voice/msg_1.ogg"}})
        if "/file/bot" in url:
            return httpx.Response(200, content=b"OggS\x00\x02fakeopus")
        if url.endswith("/sendMessage"):
            api_calls.append(("sendMessage", json.loads(request.content.decode("utf-8"))))
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 101}})
        if url.endswith("/sendVoice"):
            api_calls.append(("sendVoice", len(request.content)))
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 102}})
        return httpx.Response(404)

    async def _fake_ogg(wav_bytes: bytes):
        return b"OggSconverted"

    monkeypatch.setattr(tg_mod, "_wav_to_ogg_opus", _fake_ogg)

    class _FakeVoiceService:
        silent_mode = False
        max_stt_bytes = 5_000_000

        async def transcribe(self, audio_bytes: bytes, filename: str = "audio.ogg", language: str = "ru"):
            assert audio_bytes.startswith(b"OggS")
            return {"text": "Привет с телефона!", "language": "ru", "backend": "salute"}

        async def synthesize(self, text: str, emotion: str = "smile"):
            return b"RIFFwavreply"

    class _FakeAgent:
        async def handle_message(self, message: str, location: str = "telegram"):
            assert location == "telegram"
            assert message == "Привет с телефона!"
            return {"response": "Привет! Я рядом с тобой.", "emotion": "love"}

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    bridge = TelegramBridge(
        agent_loop=_FakeAgent(),
        memory_store=None,
        token="12345:TESTTOKEN",
        allowed_users="777",
        voice_service=_FakeVoiceService(),
        http_client=client,
    )

    update = {
        "update_id": 1,
        "message": {
            "message_id": 10,
            "from": {"id": 777},
            "chat": {"id": 777, "type": "private"},
            "voice": {"file_id": "AgAD_test", "file_size": 1024, "duration": 2},
        },
    }

    async def run():
        res = await bridge.handle_update(update)
        assert res["handled"] is True
        assert res["is_voice"] is True
        assert res["transcript"] == "Привет с телефона!"
        assert res["voice_sent"] is True
        await client.aclose()

    asyncio.run(run())
    assert [c[0] for c in api_calls] == ["sendMessage", "sendVoice"]
    assert api_calls[0][1]["text"] == "Привет! Я рядом с тобой."


def test_telegram_voice_silent_mode_skips_send_voice():
    sent_methods = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/getFile"):
            return httpx.Response(200, json={"ok": True, "result": {"file_path": "voice/m.ogg"}})
        if "/file/bot" in url:
            return httpx.Response(200, content=b"OggS\x00\x02")
        if url.endswith("/sendMessage"):
            sent_methods.append("sendMessage")
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})
        if url.endswith("/sendVoice"):
            sent_methods.append("sendVoice")
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 2}})
        return httpx.Response(404)

    class _FakeVoiceService:
        silent_mode = True
        max_stt_bytes = 5_000_000

        async def transcribe(self, audio_bytes: bytes, filename: str = "audio.ogg", language: str = "ru"):
            return {"text": "Тихий тест", "language": "ru", "backend": "http"}

        async def synthesize(self, *args, **kwargs):
            raise AssertionError("Should not synthesize in silent_mode")

    class _FakeAgent:
        async def handle_message(self, message: str, location: str = "telegram"):
            return {"response": "Поняла тебя тихо.", "emotion": "calm"}

    bridge = TelegramBridge(
        agent_loop=_FakeAgent(),
        memory_store=None,
        token="12345:TESTTOKEN",
        allowed_users="777",
        voice_service=_FakeVoiceService(),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    update = {
        "update_id": 2,
        "message": {
            "message_id": 11,
            "from": {"id": 777},
            "chat": {"id": 777, "type": "private"},
            "voice": {"file_id": "AgAD_silent", "file_size": 500},
        },
    }

    async def run():
        res = await bridge.handle_update(update)
        assert res["handled"] is True
        assert res["voice_sent"] is False
        await bridge.stop()

    asyncio.run(run())
    assert sent_methods == ["sendMessage"]
