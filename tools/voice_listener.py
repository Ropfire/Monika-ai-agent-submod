"""Windows PC Voice Listener & Barge-In Client for Monika AI Agent."""
from __future__ import annotations

import base64
from collections import deque
from dataclasses import dataclass, field
import io
import math
import os
from pathlib import Path
import re
import sys
import threading
import time
from typing import Any, Callable, Deque, Dict, List, Literal, Optional, Sequence
import uuid
import wave

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", line_buffering=True)

import httpx

VoiceMode = Literal["off", "ptt", "hands_free"]


def pcm16_to_wav_bytes(pcm_frames: Sequence[bytes], sample_rate: int = 16000) -> bytes:
    """Wrap raw mono int16 PCM frames into a valid RIFF WAV payload."""
    raw = b"".join(pcm_frames)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(raw)
    return buf.getvalue()


def pcm16_rms_norm(frame_bytes: bytes) -> float:
    """Return normalized RMS amplitude [0.0 .. 1.0] for an int16 mono PCM frame."""
    if len(frame_bytes) < 2:
        return 0.0
    n_samples = len(frame_bytes) // 2
    total = 0.0
    # Unpack int16 samples quickly without forcing numpy dependency in pure-Python paths
    import array

    arr = array.array("h")
    arr.frombytes(frame_bytes[: n_samples * 2])
    for s in arr:
        total += s * s
    return math.sqrt(total / max(1, n_samples)) / 32768.0


class CandidateAdmission:
    """Anti-noise gate requiring N consecutive VAD-positive frames before admitting speech."""

    def __init__(self, required_frames: int = 2) -> None:
        self.required_frames = max(1, int(required_frames))
        self._streak = 0
        self.admitted = False

    def reset(self) -> None:
        self._streak = 0
        self.admitted = False

    def push(self, is_speech: bool) -> bool:
        if is_speech:
            self._streak += 1
            if self._streak >= self.required_frames:
                self.admitted = True
        else:
            if not self.admitted:
                self._streak = 0
        return self.admitted


class WakeWordMatcher:
    """Dynamic Wake-Word detector with follow-up active conversation window."""

    def __init__(self, wake_word: str = "моника", follow_up_seconds: float = 30.0) -> None:
        self.wake_word = (wake_word or "моника").strip() or "моника"
        self.follow_up_seconds = max(0.0, float(follow_up_seconds))
        self.last_assistant_reply_ts: float = 0.0

    def update_wake_word(self, word: str) -> None:
        clean = (word or "").strip()
        if clean:
            self.wake_word = clean

    def mark_assistant_replied(self, now: Optional[float] = None) -> None:
        self.last_assistant_reply_ts = time.monotonic() if now is None else float(now)

    def in_follow_up_window(self, now: Optional[float] = None) -> bool:
        if self.last_assistant_reply_ts <= 0.0:
            return False
        cur = time.monotonic() if now is None else float(now)
        return (cur - self.last_assistant_reply_ts) <= self.follow_up_seconds

    def is_bare_wake_word(self, text: str) -> bool:
        """Return True if utterance contains only the wake word (with optional greeting/punctuation)."""
        clean = (text or "").strip()
        if not clean:
            return False
        aliases = [self.wake_word.lower()]
        if aliases[0] not in ("моника", "monika"):
            aliases.append("моника")
        lowered = clean.lower()
        for alias in aliases:
            pattern = re.compile(rf"^\s*(?:эй|слушай|хей|привет)?[\s,.:!-]*{re.escape(alias)}[\s,.:!?-]*$", re.IGNORECASE)
            if pattern.match(lowered):
                return True
        return False

    def match_and_strip(self, text: str, *, require_wake_word: bool = True, now: Optional[float] = None) -> Optional[str]:
        """Return cleaned utterance if admitted by wake-word or follow-up window, else None."""
        clean = (text or "").strip()
        if not clean:
            return None

        aliases = [self.wake_word.lower()]
        if aliases[0] not in ("моника", "monika"):
            aliases.append("моника")

        # Try stripping leading wake-word + optional punctuation/greeting separator
        lowered = clean.lower()
        for alias in aliases:
            pattern = re.compile(rf"^\s*(?:эй|слушай|хей|привет)?[\s,.:!-]*{re.escape(alias)}[\s,.:!-]*(.*)$", re.IGNORECASE)
            m = pattern.match(lowered)
            if m:
                # Extract tail from original string with same start offset of group(1)
                start_idx = m.start(1)
                tail = clean[start_idx:].strip()
                return tail if tail else clean

        # Also check substring match (e.g., "Можешь, Моника, помочь")
        for alias in aliases:
            if re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", lowered):
                return clean

        if not require_wake_word or self.in_follow_up_window(now=now):
            return clean
        return None


class SpeakerVerifier:
    """Optional speaker voiceprint verification using cosine similarity."""

    def __init__(
        self,
        threshold: float = 0.65,
        embed_fn: Optional[Callable[[bytes], Optional[Sequence[float]]]] = None,
        reference_embedding: Optional[Sequence[float]] = None,
    ) -> None:
        self.threshold = float(threshold)
        self._embed_fn = embed_fn
        self._ref: Optional[List[float]] = [float(x) for x in reference_embedding] if reference_embedding is not None else None

    @property
    def is_enrolled(self) -> bool:
        return self._ref is not None and self._embed_fn is not None

    @staticmethod
    def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
        if len(a) != len(b) or not a:
            return 0.0
        dot = sum(x * y for x, y in zip(a, b))
        na = math.sqrt(sum(x * x for x in a))
        nb = math.sqrt(sum(y * y for y in b))
        if na <= 1e-9 or nb <= 1e-9:
            return 0.0
        return dot / (na * nb)

    def verify(self, wav_bytes: bytes) -> bool:
        """Return True if speaker is verified (or if voiceprint is not enrolled)."""
        if not self.is_enrolled or self._embed_fn is None or self._ref is None:
            return True
        emb = self._embed_fn(wav_bytes)
        if emb is None:
            return True
        score = self._cosine(emb, self._ref)
        return score >= self.threshold


class FakeMicrophoneSource:
    """Deterministic chunk source for automated headless testing."""

    def __init__(self, frames: Sequence[bytes], frame_ms: int = 32) -> None:
        self._frames = list(frames)
        self.frame_ms = frame_ms
        self._idx = 0

    def read_frame(self) -> Optional[bytes]:
        if self._idx >= len(self._frames):
            return None
        frame = self._frames[self._idx]
        self._idx += 1
        return frame


@dataclass
class VoiceListenerConfig:
    base_url: str = "http://192.168.0.40:23334"
    api_token: str = ""
    mode: VoiceMode = "off"
    sample_rate: int = 16000
    frame_ms: int = 32
    pre_roll_ms: int = 500
    min_silence_ms: int = 850
    min_utterance_ms: int = 650
    admission_frames: int = 5
    vad_rms_threshold: float = 0.018
    barge_in_rms_threshold: float = 0.040
    follow_up_seconds: float = 30.0
    wake_arm_seconds: float = 10.0
    wake_word: str = "моника"
    ptt_vk_code: int = 0x78  # VK_F9 default
    draft_to_mas_input: bool = False


class VoiceListener:
    """
    Captures microphone audio (PTT or Hands-Free), detects speech + wake-word,
    handles 3-step barge-in cancellation, and routes Monika replies either into
    MAS (`POST /api/voice/mas-inbox`) or direct PC audio playback.
    """

    def __init__(
        self,
        cfg: VoiceListenerConfig,
        *,
        http_client: Optional[httpx.Client] = None,
        vad_fn: Optional[Callable[[bytes], float]] = None,
        is_mas_foreground_fn: Optional[Callable[[], bool]] = None,
        play_wav_fn: Optional[Callable[[bytes, str], None]] = None,
        stop_audio_fn: Optional[Callable[[], None]] = None,
        on_status_fn: Optional[Callable[[str], None]] = None,
        speaker_verifier: Optional[SpeakerVerifier] = None,
    ) -> None:
        self.cfg = cfg
        self.mode: VoiceMode = cfg.mode
        self._http = http_client or httpx.Client(
            base_url=cfg.base_url.rstrip("/"),
            timeout=httpx.Timeout(120.0, connect=3.0),
            trust_env=False,
        )
        self._vad_fn = vad_fn
        self._is_mas_foreground_fn = is_mas_foreground_fn or (lambda: False)
        self._play_wav_fn = play_wav_fn or self._default_play_wav
        self._stop_audio_fn = stop_audio_fn or (lambda: None)
        self._on_status_fn = on_status_fn
        self.speaker_verifier = speaker_verifier or SpeakerVerifier()

        self.wake_matcher = WakeWordMatcher(cfg.wake_word, follow_up_seconds=cfg.follow_up_seconds)
        self.admission = CandidateAdmission(required_frames=cfg.admission_frames)
        pre_frames = max(1, cfg.pre_roll_ms // max(1, cfg.frame_ms))
        self.pre_roll: Deque[bytes] = deque(maxlen=pre_frames)

        self.active_speech_id: str = uuid.uuid4().hex[:12]
        self.is_tts_playing: bool = False
        self.barge_in_count: int = 0
        self.turns_completed: int = 0
        self.last_transcript: str = ""
        self.last_reply: str = ""
        self.stop_event = threading.Event()

        self._lock = threading.Lock()
        self._recording: bool = False
        self._speech_frames: List[bytes] = []
        self._silence_frames: int = 0
        self._last_ww_sync: float = 0.0
        self._audio_thread: Optional[threading.Thread] = None
        self._async_dispatch: bool = False
        self._turn_lock = threading.Lock()
        self._wake_armed_until: float = 0.0

    def _emit_status(self, text: str) -> None:
        if self._on_status_fn is not None and text:
            try:
                self._on_status_fn(text)
            except Exception:
                pass

    def _headers(self) -> Dict[str, str]:
        h: Dict[str, str] = {}
        if self.cfg.api_token:
            h["Authorization"] = f"Bearer {self.cfg.api_token}"
        return h

    def set_mode(self, mode: VoiceMode) -> None:
        self.mode = mode
        self._recording = False
        self._speech_frames.clear()
        self._wake_armed_until = 0.0
        self.admission.reset()

    def _speech_score(self, frame: bytes) -> float:
        if self._vad_fn is not None:
            return float(self._vad_fn(frame))
        return pcm16_rms_norm(frame)

    def _default_play_wav(self, wav_bytes: bytes, speech_id: str) -> None:
        try:
            import winsound  # type: ignore[import-not-found]
        except Exception:
            return
        if speech_id != self.active_speech_id:
            return
        self.is_tts_playing = True
        try:
            winsound.PlaySound(wav_bytes, winsound.SND_MEMORY)
        finally:
            if speech_id == self.active_speech_id:
                self.is_tts_playing = False

    def trigger_barge_in(self, reason: str = "voice_barge_in") -> str:
        """3-step Barge-In: rotate speech_id, cut local audio, reset state."""
        with self._lock:
            self.active_speech_id = uuid.uuid4().hex[:12]
            self.is_tts_playing = False
            self.barge_in_count += 1
        try:
            if sys.platform == "win32":
                import winsound  # type: ignore[import-not-found]

                winsound.PlaySound(None, 0)
        except Exception:
            pass
        try:
            self._stop_audio_fn()
        except Exception:
            pass
        print(f"[VoiceListener] ⚡ Barge-In triggered ({reason}) -> new speech_id={self.active_speech_id}", flush=True)
        return self.active_speech_id

    def sync_wake_word(self, force: bool = False) -> str:
        now = time.monotonic()
        if not force and (now - self._last_ww_sync) < 30.0:
            return self.wake_matcher.wake_word
        self._last_ww_sync = now
        try:
            resp = self._http.get("/api/voice/wake-word", headers=self._headers())
            if resp.status_code == 200:
                ww = str(resp.json().get("wake_word") or "").strip()
                if ww:
                    self.wake_matcher.update_wake_word(ww)
        except Exception:
            pass
        return self.wake_matcher.wake_word

    def process_utterance_wav(self, wav_bytes: bytes, *, require_wake_word: bool = True) -> Optional[Dict[str, Any]]:
        """Transcribe WAV, check voiceprint & wake-word, send to chat, and deliver audio or MAS inbox."""
        if not wav_bytes:
            return None

        if not self.speaker_verifier.verify(wav_bytes):
            print("[VoiceListener] Ignored utterance: non-target speaker voiceprint", flush=True)
            return {"status": "rejected_speaker"}

        turn_speech_id = self.active_speech_id
        if not require_wake_word or time.monotonic() <= self._wake_armed_until:
            self._emit_status("⏳ Распознаю речь...")
        b64 = base64.b64encode(wav_bytes).decode("ascii")
        tr_resp = self._http.post(
            "/api/voice/transcribe",
            headers=self._headers(),
            json={"audio_base64": b64, "filename": "mic.wav", "language": "ru"},
        )
        if tr_resp.status_code != 200:
            print(f"[VoiceListener] STT error HTTP {tr_resp.status_code}: {tr_resp.text[:160]}", flush=True)
            self._emit_status(f"⚠️ STT ошибка HTTP {tr_resp.status_code}")
            return {"status": "stt_error", "code": tr_resp.status_code}

        raw_text = str(tr_resp.json().get("text") or "").strip()
        if not raw_text:
            return {"status": "empty_transcript"}

        armed_now = require_wake_word and (time.monotonic() <= self._wake_armed_until)
        if require_wake_word and self.wake_matcher.is_bare_wake_word(raw_text):
            self._wake_armed_until = time.monotonic() + max(2.0, float(self.cfg.wake_arm_seconds))
            print(f"[VoiceListener] Wake-word '{self.wake_matcher.wake_word}' активирован на {self.cfg.wake_arm_seconds:.0f}s", flush=True)
            self._emit_status(f"🎙️ {self.wake_matcher.wake_word.capitalize()} слушает... говорите")
            return {"status": "wake_armed", "wake_word": self.wake_matcher.wake_word}

        if armed_now:
            self._wake_armed_until = 0.0
            cleaned = self.wake_matcher.match_and_strip(raw_text, require_wake_word=False) or raw_text
        else:
            cleaned = self.wake_matcher.match_and_strip(raw_text, require_wake_word=require_wake_word)
            if cleaned is None:
                print(f"[VoiceListener] Ignored ambient speech without wake-word '{self.wake_matcher.wake_word}': {raw_text!r}", flush=True)
                return {"status": "ignored_no_wake_word", "text": raw_text}

        if turn_speech_id != self.active_speech_id:
            return {"status": "cancelled_barge_in"}

        self.last_transcript = cleaned
        self._emit_status(f"🗣️ Вы: {cleaned}")
        mas_fg = bool(self._is_mas_foreground_fn())
        if mas_fg and self.cfg.draft_to_mas_input:
            self.turns_completed += 1
            inbox_resp = self._http.post(
                "/api/voice/mas-inbox",
                headers=self._headers(),
                json={
                    "user_text": cleaned,
                    "reply": "",
                    "emotion": "smile",
                    "segments": [],
                    "draft_only": True,
                },
            )
            if inbox_resp.status_code != 200:
                self._emit_status(f"⚠️ Ошибка доставки черновика HTTP {inbox_resp.status_code}")
                return {"status": "inbox_error", "code": inbox_resp.status_code, "transcript": cleaned}
            self._emit_status("✏️ Текст в окне игры — отредактируйте и нажмите Enter")
            return {"status": "drafted_mas", "transcript": cleaned}

        chat_resp = self._http.post(
            "/api/chat",
            headers=self._headers(),
            json={
                "message": cleaned,
                "location": "spaceroom" if mas_fg else "voice_call",
                "context": {
                    "use_tools": True,
                    "source": "voice_listener",
                    "structured_dialogue": mas_fg,
                },
            },
        )
        if chat_resp.status_code != 200:
            self._emit_status(f"⚠️ Ошибка ответа HTTP {chat_resp.status_code}")
            return {"status": "chat_error", "code": chat_resp.status_code}

        chat_data = chat_resp.json()
        if turn_speech_id != self.active_speech_id:
            return {"status": "cancelled_after_chat"}

        reply = str(chat_data.get("response") or "").strip()
        emotion = str(chat_data.get("emotion") or "smile")
        segments = chat_data.get("segments") or [{"expression": chat_data.get("expression", "1eua"), "text": reply}]
        self.last_reply = reply
        self.turns_completed += 1
        self.wake_matcher.mark_assistant_replied()

        if mas_fg:
            self._http.post(
                "/api/voice/mas-inbox",
                headers=self._headers(),
                json={
                    "user_text": cleaned,
                    "reply": reply,
                    "emotion": emotion,
                    "segments": segments,
                },
            )
            self._emit_status("💬 Доставлено Монике в игру")
            return {"status": "delivered_mas", "transcript": cleaned, "reply": reply}

        if reply:
            self._emit_status(f"💬 Моника: {reply}")

        # Outside MAS: synthesize and play each segment sequentially (checking barge-in before playback)
        try:
            tts_items = [
                seg for seg in segments
                if isinstance(seg, dict) and str(seg.get("text") or "").strip()
            ]
            if not tts_items and reply:
                tts_items = [{"expression": emotion, "text": reply}]

            total_tts_bytes = 0
            for seg in tts_items:
                if turn_speech_id != self.active_speech_id:
                    return {"status": "cancelled_barge_in"}
                seg_text = str(seg.get("text") or "").strip()
                seg_emo = str(seg.get("expression") or emotion or "smile")
                tts_resp = self._http.post(
                    "/api/voice/synthesize",
                    headers=self._headers(),
                    json={"text": seg_text, "emotion": seg_emo, "force": False},
                )
                if tts_resp.status_code == 200 and tts_resp.content and turn_speech_id == self.active_speech_id:
                    total_tts_bytes += len(tts_resp.content)
                    self._play_wav_fn(tts_resp.content, turn_speech_id)
                elif tts_resp.status_code != 200:
                    print(f"[VoiceListener] Direct TTS HTTP {tts_resp.status_code}: {tts_resp.text[:120]}", flush=True)
            if total_tts_bytes > 0:
                return {"status": "played_pc", "transcript": cleaned, "reply": reply, "tts_bytes": total_tts_bytes}
        except Exception as exc:
            print(f"[VoiceListener] Direct TTS playback skipped: {exc}", flush=True)

        return {"status": "chat_only", "transcript": cleaned, "reply": reply}

    def _dispatch_utterance(self, wav: bytes, *, require_wake_word: bool) -> Optional[Dict[str, Any]]:
        if not self._async_dispatch:
            return self.process_utterance_wav(wav, require_wake_word=require_wake_word)

        def _worker() -> None:
            if not self._turn_lock.acquire(timeout=1.5):
                return
            try:
                res = self.process_utterance_wav(wav, require_wake_word=require_wake_word)
                if res and res.get("transcript"):
                    print(f"[VoiceListener] -> {res['transcript']!r} ({res.get('status')})", flush=True)
                elif res and res.get("status") not in (None, "too_short", "ignored_no_wake_word", "empty_transcript"):
                    print(f"[VoiceListener] status={res.get('status')}", flush=True)
            except Exception as exc:
                print(f"[VoiceListener] Turn worker error: {exc}", flush=True)
            finally:
                self._turn_lock.release()

        threading.Thread(target=_worker, daemon=True, name="monika-voice-turn").start()
        return {"status": "queued"}

    def feed_frame(self, frame_bytes: bytes, *, ptt_pressed: bool = False) -> Optional[Dict[str, Any]]:
        """Process one 32ms PCM16 frame through VAD, Admission, Endpointing, and Barge-In."""
        if self.mode == "off" or not frame_bytes:
            return None

        self.pre_roll.append(frame_bytes)
        score = self._speech_score(frame_bytes)
        threshold = self.cfg.barge_in_rms_threshold if self.is_tts_playing else self.cfg.vad_rms_threshold
        is_speech = score >= threshold

        if self.mode == "ptt":
            if ptt_pressed:
                if not self._recording:
                    if self.is_tts_playing:
                        self.trigger_barge_in("ptt_press")
                    self._recording = True
                    self._speech_frames = list(self.pre_roll)
                else:
                    self._speech_frames.append(frame_bytes)
                return None
            if self._recording:
                self._recording = False
                frames = list(self._speech_frames)
                self._speech_frames.clear()
                wav = pcm16_to_wav_bytes(frames, sample_rate=self.cfg.sample_rate)
                return self._dispatch_utterance(wav, require_wake_word=False)
            return None

        # Hands-Free VAD + CandidateAdmission + Smart-Turn tail silence
        admitted = self.admission.push(is_speech)
        if not self._recording:
            if admitted:
                if self.is_tts_playing:
                    self.trigger_barge_in("vad_speech_while_tts")
                self._recording = True
                self._silence_frames = 0
                self._speech_frames = list(self.pre_roll)
            return None

        self._speech_frames.append(frame_bytes)
        if is_speech:
            self._silence_frames = 0
            return None

        self._silence_frames += 1
        silence_limit = max(2, self.cfg.min_silence_ms // max(1, self.cfg.frame_ms))
        if self._silence_frames >= silence_limit:
            frames = list(self._speech_frames)
            self._speech_frames.clear()
            self._recording = False
            self.admission.reset()
            self._silence_frames = 0
            total_ms = len(frames) * self.cfg.frame_ms
            if total_ms < self.cfg.min_utterance_ms:
                return {"status": "too_short"}
            wav = pcm16_to_wav_bytes(frames, sample_rate=self.cfg.sample_rate)
            return self._dispatch_utterance(wav, require_wake_word=True)
        return None

    def flush_pending(self, *, require_wake_word: Optional[bool] = None) -> Optional[Dict[str, Any]]:
        """Force-flush buffered utterance at end of stream (useful for EOF / tests)."""
        if not self._recording or not self._speech_frames:
            return None
        frames = list(self._speech_frames)
        self._speech_frames.clear()
        self._recording = False
        self.admission.reset()
        self._silence_frames = 0
        wav = pcm16_to_wav_bytes(frames, sample_rate=self.cfg.sample_rate)
        req_ww = (self.mode == "hands_free") if require_wake_word is None else require_wake_word
        return self.process_utterance_wav(wav, require_wake_word=req_ww)

    def run_source(self, source: FakeMicrophoneSource, *, ptt_states: Optional[Sequence[bool]] = None) -> List[Dict[str, Any]]:
        """Run synchronously over a FakeMicrophoneSource (for tests / offline clips)."""
        events: List[Dict[str, Any]] = []
        idx = 0
        while not self.stop_event.is_set():
            frame = source.read_frame()
            if frame is None:
                break
            ptt = bool(ptt_states[idx]) if ptt_states and idx < len(ptt_states) else False
            idx += 1
            res = self.feed_frame(frame, ptt_pressed=ptt)
            if res is not None:
                events.append(res)
        tail = self.flush_pending()
        if tail is not None:
            events.append(tail)
        return events

    def run_live_microphone_loop(self) -> None:
        """Blocking capture loop via sounddevice (runs inside daemon thread from pc_observer tray)."""
        try:
            import sounddevice as sd  # type: ignore[import-not-found]
        except Exception as exc:
            print(f"[VoiceListener] sounddevice unavailable ({exc}); live mic disabled.", flush=True)
            return

        blocksize = max(160, int(self.cfg.sample_rate * self.cfg.frame_ms / 1000))
        print(f"[VoiceListener] Микрофон активен ({self.cfg.sample_rate}Hz, block={blocksize}, mode={self.mode})", flush=True)

        self._async_dispatch = True

        ptt_state = {"latched": False, "prev_down": False, "down_at": 0.0, "last_speech": 0.0}

        def _raw_ptt_state() -> Tuple[bool, bool]:
            if sys.platform != "win32":
                return False, False
            try:
                import ctypes

                st = ctypes.windll.user32.GetAsyncKeyState(self.cfg.ptt_vk_code)
                return bool(st & 0x8000), bool(st & 0x0001)
            except Exception:
                return False, False

        def _effective_ptt_pressed(frame_bytes: bytes) -> bool:
            down, edge = _raw_ptt_state()
            now = time.monotonic()
            prev = ptt_state["prev_down"]
            if (down and not prev) or (edge and not prev):
                ptt_state["down_at"] = now
                if ptt_state["latched"]:
                    # Second tap ends latched recording immediately
                    ptt_state["latched"] = False
                    ptt_state["prev_down"] = down
                    return False
            if not down and prev:
                held = now - ptt_state["down_at"]
                if held < 0.35 and self._recording:
                    # Short tap toggles hands-free PTT latch until second tap or 1.8s post-speech silence
                    ptt_state["latched"] = True
                    ptt_state["last_speech"] = now
            ptt_state["prev_down"] = down
            if ptt_state["latched"]:
                if self._speech_score(frame_bytes) >= self.cfg.vad_rms_threshold:
                    ptt_state["last_speech"] = now
                elif (now - ptt_state["last_speech"]) > 2.2 and (now - ptt_state["down_at"]) > 1.2:
                    ptt_state["latched"] = False
                    return False
                return True
            return down

        try:
            with sd.RawInputStream(samplerate=self.cfg.sample_rate, channels=1, dtype="int16", blocksize=blocksize) as stream:
                was_off = self.mode == "off"
                while not self.stop_event.is_set():
                    if self.mode == "off":
                        was_off = True
                        ptt_state["latched"] = False
                        time.sleep(0.15)
                        continue
                    if was_off:
                        was_off = False
                        try:
                            avail = getattr(stream, "read_available", 0)
                            if avail and avail > 0:
                                stream.read(avail)
                        except Exception:
                            pass
                    self.sync_wake_word(force=False)
                    raw, _overflow = stream.read(blocksize)
                    frame_bytes = bytes(raw)
                    was_rec = self._recording
                    ptt_flag = _effective_ptt_pressed(frame_bytes) if self.mode == "ptt" else False
                    res = self.feed_frame(frame_bytes, ptt_pressed=ptt_flag)
                    if self.mode == "ptt" and not was_rec and self._recording:
                        print("[VoiceListener] PTT (F9): запись...", flush=True)
                        self._emit_status("🎙️ Слушаю (F9)...")
                    elif self.mode == "hands_free" and not was_rec and self._recording and time.monotonic() <= self._wake_armed_until:
                        self._emit_status("🎙️ Запись команды...")
                    if res and res.get("transcript"):
                        print(f"[VoiceListener] -> {res['transcript']!r} ({res.get('status')})", flush=True)
        except Exception as exc:
            print(f"[VoiceListener] Mic loop error: {exc}", flush=True)
        finally:
            self._async_dispatch = False


def main() -> int:
    cfg = VoiceListenerConfig(
        base_url=os.getenv("MONIKA_BASE_URL", "http://192.168.0.40:23334"),
        api_token=os.getenv("MONIKA_API_TOKEN", ""),
        mode="hands_free",
    )
    listener = VoiceListener(cfg)
    listener.sync_wake_word(force=True)
    listener.run_live_microphone_loop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
