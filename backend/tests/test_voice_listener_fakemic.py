"""Tests for tools/voice_listener.py using FakeMicrophoneSource."""
from __future__ import annotations

import json
import struct
import time

import httpx

from tools.voice_listener import (
    CandidateAdmission,
    FakeMicrophoneSource,
    SpeakerVerifier,
    VoiceListener,
    VoiceListenerConfig,
    WakeWordMatcher,
)


def _pcm_frame(amp: int, n_samples: int = 512) -> bytes:
    # 512 samples @ 16kHz = 32ms frame
    return struct.pack(f"<{n_samples}h", *([amp] * n_samples))


def test_candidate_admission_rejects_single_click():
    adm = CandidateAdmission(required_frames=2)
    assert adm.push(True) is False
    assert adm.push(False) is False  # reset
    assert adm.push(True) is False
    assert adm.push(True) is True


def test_wake_word_matcher_and_follow_up_window():
    m = WakeWordMatcher("Солнышко", follow_up_seconds=30.0)
    assert m.match_and_strip("просто фон без обращения", require_wake_word=True, now=10.0) is None
    assert m.match_and_strip("Эй, Солнышко, расскажи анекдот", require_wake_word=True, now=10.0) == "расскажи анекдот"
    # Native alias "Моника" also admitted
    assert m.match_and_strip("Моника, как настроение?", require_wake_word=True, now=10.0) == "как настроение?"
    # Follow-up window admits next phrase without repeating wake word
    m.mark_assistant_replied(now=100.0)
    assert m.match_and_strip("а что насчёт кофе?", require_wake_word=True, now=115.0) == "а что насчёт кофе?"
    assert m.match_and_strip("а что насчёт кофе?", require_wake_word=True, now=145.0) is None


def test_voice_listener_hands_free_mas_and_barge_in():
    inbox_posts = []
    played_clips = []
    stopped = []
    transcripts = iter([
        "фоновый разговор",
        "Моника, как дела",
        "Моника, перебиваю тебя",
    ])

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/voice/transcribe":
            return httpx.Response(200, json={"text": next(transcripts, ""), "language": "ru"})
        if path == "/api/chat":
            body = json.loads(request.content.decode("utf-8"))
            return httpx.Response(200, json={"response": f"Ответ на: {body['message']}", "emotion": "smile", "expression": "1eua"})
        if path == "/api/voice/mas-inbox":
            inbox_posts.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(200, json={"ok": True})
        if path == "/api/voice/synthesize":
            return httpx.Response(200, content=b"RIFFfakewavdata", headers={"content-type": "audio/wav"})
        return httpx.Response(404)

    loud = _pcm_frame(8000)
    quiet = _pcm_frame(10)
    # Sequence: 1) single loud click (must be rejected by admission),
    # 2) utterance 1 (ambient, no wake-word),
    # 3) utterance 2 ("Моника, как дела") -> MAS foreground -> delivered to mas-inbox.
    frames = (
        [loud, quiet, quiet]  # click ignored
        + [loud] * 12 + [quiet] * 20  # ambient ignored (no wake-word)
        + [loud] * 12 + [quiet] * 20  # "Моника, как дела"
    )
    src = FakeMicrophoneSource(frames)
    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://mock")

    listener = VoiceListener(
        VoiceListenerConfig(
            mode="hands_free",
            min_silence_ms=400,
            min_utterance_ms=200,
            admission_frames=2,
            follow_up_seconds=0.0,  # disable follow-up so only explicit wake-word test fires
        ),
        http_client=client,
        is_mas_foreground_fn=lambda: True,
        play_wav_fn=lambda b, sid: played_clips.append((b, sid)),
        stop_audio_fn=lambda: stopped.append(True),
    )

    events = listener.run_source(src)
    assert any(e.get("status") == "ignored_no_wake_word" for e in events)
    assert any(e.get("status") == "delivered_mas" and e.get("transcript") == "как дела" for e in events)
    assert len(inbox_posts) == 1
    assert inbox_posts[0]["reply"] == "Ответ на: как дела"

    # Now verify Barge-In & external playback outside MAS
    listener._is_mas_foreground_fn = lambda: False
    listener.is_tts_playing = True
    # Utterance 3 arrives while TTS is playing -> triggers barge-in + plays new TTS
    src2 = FakeMicrophoneSource([loud] * 12 + [quiet] * 20)
    events2 = listener.run_source(src2)
    assert listener.barge_in_count == 1
    assert len(stopped) >= 1
    assert any(e.get("status") == "played_pc" for e in events2)
    assert len(played_clips) == 1


def test_voiceprint_speaker_verifier():
    verifier = SpeakerVerifier(
        threshold=0.8,
        reference_embedding=[1.0, 0.0, 0.0],
        embed_fn=lambda wav: [0.1, 0.9, 0.0] if b"stranger" in wav else [0.99, 0.05, 0.0],
    )
    assert verifier.verify(b"owner audio") is True
    assert verifier.verify(b"stranger audio") is False


def test_voice_listener_draft_to_mas_input_skips_chat_and_pushes_draft():
    inbox_posts = []
    chat_calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/voice/transcribe":
            return httpx.Response(200, json={"text": "Моника, поправь текст перед отправкой", "language": "ru"})
        if path == "/api/chat":
            chat_calls.append(request.content)
            return httpx.Response(200, json={"response": "Не должно вызываться"})
        if path == "/api/voice/mas-inbox":
            inbox_posts.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404)

    loud = _pcm_frame(8000)
    quiet = _pcm_frame(10)
    src = FakeMicrophoneSource([loud] * 10 + [quiet] * 18)
    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://mock")
    listener = VoiceListener(
        VoiceListenerConfig(
            mode="hands_free",
            min_silence_ms=350,
            min_utterance_ms=150,
            admission_frames=2,
            draft_to_mas_input=True,
        ),
        http_client=client,
        is_mas_foreground_fn=lambda: True,
    )
    events = listener.run_source(src)
    assert any(e.get("status") == "drafted_mas" for e in events)
    assert len(chat_calls) == 0
    assert len(inbox_posts) == 1
    assert inbox_posts[0]["draft_only"] is True
    assert inbox_posts[0]["reply"] == ""
    assert inbox_posts[0]["user_text"] == "поправь текст перед отправкой"


def test_voice_listener_bare_wake_word_arms_one_shot_command_and_disarms():
    inbox_posts = []
    transcripts = iter([
        "Моника.",
        "проверь свет в комнате",
        "фоновая фраза без имени",
    ])

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/voice/transcribe":
            return httpx.Response(200, json={"text": next(transcripts, ""), "language": "ru"})
        if path == "/api/voice/mas-inbox":
            inbox_posts.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404)

    loud = _pcm_frame(8000)
    quiet = _pcm_frame(10)
    frames = (
        [loud] * 10 + [quiet] * 20
        + [loud] * 10 + [quiet] * 20
        + [loud] * 10 + [quiet] * 20
    )
    src = FakeMicrophoneSource(frames)
    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://mock")
    listener = VoiceListener(
        VoiceListenerConfig(
            mode="hands_free",
            min_silence_ms=350,
            min_utterance_ms=150,
            admission_frames=2,
            follow_up_seconds=0.0,
            wake_arm_seconds=10.0,
            draft_to_mas_input=True,
        ),
        http_client=client,
        is_mas_foreground_fn=lambda: True,
    )
    events = listener.run_source(src)
    statuses = [e.get("status") for e in events]
    assert "wake_armed" in statuses
    assert "drafted_mas" in statuses
    assert "ignored_no_wake_word" in statuses
    assert len(inbox_posts) == 1
    assert inbox_posts[0]["user_text"] == "проверь свет в комнате"
