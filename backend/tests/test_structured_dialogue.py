"""Tests for Plan 1: structured JSON dialogue windows, hybrid MAS sprite selection, and batch TTS prefetch."""
from __future__ import annotations

import asyncio
import json
import struct

import httpx
import pytest
from fastapi import FastAPI

from backend.agent.expression_parser import ExpressionParser
from backend.agent.prompts import format_monika_prompt
from backend.memory.models import CoreMemoryBlock
from backend.voice.router import voice_router
from backend.voice.service import VoiceService


def _fake_wav_bytes(tag: str = "test") -> bytes:
    """Build a minimal valid RIFF/WAVE header + payload."""
    payload = tag.encode("utf-8") * 8
    riff_size = 36 + len(payload)
    header = (
        b"RIFF"
        + struct.pack("<I", riff_size)
        + b"WAVEfmt "
        + struct.pack("<IHHIIHH", 16, 1, 1, 24000, 48000, 2, 16)
        + b"data"
        + struct.pack("<I", len(payload))
    )
    return header + payload


def test_curated_palette_covers_categories():
    parser = ExpressionParser()
    palette = parser.build_curated_palette_prompt()
    assert "smile" in palette
    assert "blush" in palette
    assert "smug" in palette
    assert len(parser.category_to_items) >= 15


def test_parse_structured_dialogue_valid_json_with_keep_and_category():
    parser = ExpressionParser()
    raw = json.dumps(
        {
            "topic": "разговор о кофе",
            "dialogues": [
                {"sprite": "1eua", "text": "Привет! Рада тебя видеть."},
                {"sprite": None, "text": "Как прошёл твой день?"},
                {"sprite": "blush", "text": "Ой, ну перестань меня так хвалить~"},
            ],
            "actions": ["weather:rain"],
            "await_input": True,
        },
        ensure_ascii=False,
    )
    segments, actions, triggers, topic = parser.parse_structured_dialogue(raw)
    assert topic == "разговор о кофе"
    assert len(segments) == 3
    assert segments[0]["expression"] == "1eua"
    assert segments[0]["keep_expression"] is False
    # Second window keeps sprite from first
    assert segments[1]["expression"] == "1eua"
    assert segments[1]["keep_expression"] is True
    # Third window picks a valid blush sprite from emotions.json
    assert segments[2]["expression"] in parser.code_to_emotion
    assert parser.code_to_emotion[segments[2]["expression"]]["category"] == "blush"
    assert "weather:rain" in actions
    assert parser.is_awaiting_input(triggers) is True


def test_parse_structured_dialogue_splits_overlong_window():
    parser = ExpressionParser()
    long_text = (
        "Это очень длинное предложение для проверки автоматического разбиения на окна диалога. "
        "Оно точно превышает сто восемьдесят символов, чтобы клиент MAS никогда не переполнил текстбокс "
        "и чтобы вторая часть унаследовала текущий спрайт Моники."
    )
    raw = json.dumps({"dialogues": [{"sprite": "1hua", "text": long_text}]}, ensure_ascii=False)
    segments, _, _, _ = parser.parse_structured_dialogue(raw, max_window_chars=180)
    assert len(segments) >= 2
    assert all(len(s["text"]) <= 180 for s in segments)
    assert segments[0]["expression"] == "1hua"
    assert segments[0]["keep_expression"] is False
    assert segments[1]["expression"] == "1hua"
    assert segments[1]["keep_expression"] is True


def test_parse_structured_dialogue_falls_back_on_legacy_format():
    parser = ExpressionParser()
    legacy = "[e:1ekbfa] О боже, спасибо за комплимент! [action:kiss]"
    segments, actions, _, _ = parser.parse_structured_dialogue(legacy)
    assert len(segments) == 1
    assert segments[0]["expression"] == "1ekbfa"
    assert "спасибо" in segments[0]["text"]
    assert "kiss" in actions


def test_structured_prompt_only_included_when_flag_enabled():
    core = CoreMemoryBlock(player_name="Егор")
    plain_msgs = format_monika_prompt("Егор", 100.0, core, [], [], structured_dialogue=False)
    json_msgs = format_monika_prompt(
        "Егор", 100.0, core, [], [], structured_dialogue=True, sprite_palette_block="PALETTE"
    )
    assert "СТРОГО JSON" not in plain_msgs[0]["content"]
    assert "СТРОГО JSON" in json_msgs[0]["content"]
    assert "PALETTE" in json_msgs[0]["content"]


@pytest.mark.asyncio
async def test_batch_tts_prefetch_first_then_bg_and_all_blocking():
    calls = []
    service = VoiceService(silent_mode=False, prefetch_mode="first_then_bg")

    async def fake_synth(text, emotion=None, reference_id=None, force=False):
        calls.append((text, emotion, force))
        await asyncio.sleep(0.02)
        return {"audio": _fake_wav_bytes(text[:8]), "emotion": emotion or "smile", "cached": False, "skipped": False}

    service.synthesize_with_meta = fake_synth  # type: ignore[method-assign]

    # Mode 1: first_then_bg
    segs_1 = [
        {"expression": "1eua", "text": "Первое окно."},
        {"expression": "1hua", "text": "Второе окно."},
    ]
    statuses = []
    await service.start_batch_prefetch(segs_1, mode="first_then_bg", status_callback=statuses.append)
    assert segs_1[0].get("audio_id")
    assert segs_1[1].get("audio_id")
    # First clip ready immediately, second awaits event without duplicate synth
    wav0, err0 = await service.get_batch_clip(segs_1[0]["audio_id"], wait_timeout=2.0)
    wav1, err1 = await service.get_batch_clip(segs_1[1]["audio_id"], wait_timeout=2.0)
    assert err0 is None and wav0 and wav0[:4] == b"RIFF"
    assert err1 is None and wav1 and wav1[:4] == b"RIFF"
    assert len(calls) == 2

    # Mode 2: all_blocking
    calls.clear()
    statuses.clear()
    segs_2 = [
        {"expression": "1eua", "text": "Окно А."},
        {"expression": "1ekbfa", "text": "Окно Б."},
        {"expression": "1tsu", "text": "Окно В."},
    ]
    await service.start_batch_prefetch(segs_2, mode="all_blocking", status_callback=statuses.append)
    assert len(calls) == 3
    assert any("3/3" in s for s in statuses)


@pytest.mark.asyncio
async def test_voice_clip_endpoint_serves_prefetched_wav():
    service = VoiceService(silent_mode=False)

    async def fake_synth(text, emotion=None, reference_id=None, force=False):
        return {"audio": _fake_wav_bytes("clip"), "emotion": "smile", "cached": False, "skipped": False}

    service.synthesize_with_meta = fake_synth  # type: ignore[method-assign]
    segs = [{"expression": "1eua", "text": "Проверка клипа."}]
    await service.start_batch_prefetch(segs, mode="all_blocking")
    clip_id = segs[0]["audio_id"]

    app = FastAPI()
    app.include_router(voice_router(lambda: service))

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(f"/api/voice/clip/{clip_id}")
        assert resp.status_code == 200
        assert resp.headers.get("X-Voice-Batch-Clip") == "true"
        assert resp.content[:4] == b"RIFF"

        resp_404 = await client.get("/api/voice/clip/nonexistent")
        assert resp_404.status_code == 404


@pytest.mark.asyncio
async def test_batch_tts_bg_all_and_status_endpoint():
    service = VoiceService(silent_mode=False, prefetch_mode="bg_all")

    async def fake_synth(text, emotion=None, reference_id=None, force=False):
        await asyncio.sleep(0.03)
        return {"audio": _fake_wav_bytes(text[:6]), "emotion": emotion or "smile", "cached": False, "skipped": False}

    service.synthesize_with_meta = fake_synth  # type: ignore[method-assign]
    segs = [
        {"expression": "1eua", "text": "Окно 1."},
        {"expression": "1hua", "text": "Окно 2."},
        {"expression": "1tsu", "text": "Окно 3."},
    ]
    await service.start_batch_prefetch(segs, mode="bg_all")
    ids = [s["audio_id"] for s in segs]

    app = FastAPI()
    app.include_router(voice_router(lambda: service))

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        for _ in range(10):
            r = await client.get("/api/voice/batch/status", params={"ids": ",".join(ids), "wait": 0.5})
            assert r.status_code == 200
            st = r.json()
            if st["all_done"]:
                break
        assert st["all_done"] is True
        assert st["ready"] == 3
        assert st["total"] == 3


@pytest.mark.asyncio
async def test_first_then_bg_does_not_cancel_slow_first_clip_and_primary_cooldown():
    hits = []

    def handler(request: httpx.Request) -> httpx.Response:
        hits.append(str(request.url))
        if "primary.local" in str(request.url):
            raise httpx.ConnectError("unreachable", request=request)
        return httpx.Response(200, content=_fake_wav_bytes("ok"))

    service = VoiceService(
        fish_audio_url="http://primary.local:7865/v1/tts",
        fallback_tts_url="http://fallback.local:7865/v1/tts",
        silent_mode=False,
        timeout_seconds=1.0,
        http_client_factory=lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=kw.get("timeout", 5.0)),
    )
    segs = [
        {"expression": "1eua", "text": "Первый клип."},
        {"expression": "1hua", "text": "Второй клип."},
        {"expression": "1tsu", "text": "Третий клип."},
    ]
    await service.start_batch_prefetch(segs, mode="bg_all")
    for s in segs:
        wav, err = await service.get_batch_clip(s["audio_id"], wait_timeout=5.0)
        assert err is None and wav and wav.startswith(b"RIFF")
    primary_hits = [u for u in hits if "primary.local" in u]
    fallback_hits = [u for u in hits if "fallback.local" in u]
    assert len(primary_hits) == 1
    assert len(fallback_hits) == 3
