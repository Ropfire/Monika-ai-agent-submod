"""Voice subsystem (Phase 4): Fish Audio TTS, Silent Mode, LRU cache, and STT adapter."""
from __future__ import annotations

import asyncio
import importlib.util
import io
import json
import logging
import os
import re
import time
import uuid
from collections import OrderedDict, deque
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

import httpx

from backend.voice.stt_cascade import STTCascade, STTProviderProfile

logger = logging.getLogger("monika.voice")

DEFAULT_FISH_AUDIO_URL = "http://192.168.0.9:7860/v1/tts"
DEFAULT_EMOTIONS_FILE = Path(__file__).resolve().parent.parent / "agent" / "emotions.json"

# Mapping of Monika MAS emotion categories & common aliases to Fish Audio native tags.
MAS_EMOTION_TO_FISH_TAG: Dict[str, str] = {
    "smile": "[warmly]",
    "happy": "[excited]",
    "delight": "[excited]",
    "excited": "[excited]",
    "laugh": "[chuckle]",
    "blush": "[whisper]",
    "shy": "[whisper]",
    "love": "[warmly]",
    "tender": "[warmly]",
    "gaze": "[warmly]",
    "relaxed": "[calm]",
    "calm": "[calm]",
    "worry": "[sigh]",
    "sad": "[sigh]",
    "longing": "[sigh]",
    "thinking": "[thoughtful]",
    "curious": "[thoughtful]",
    "surprised": "[gasp]",
    "surprise": "[gasp]",
    "serious": "[solemn]",
    "angry": "[coldly]",
    "smug": "[sarcastic]",
    "playful": "[chuckle]",
    "awkward": "[chuckle]",
    "nervous": "[whisper]",
    "neutral": "",
}

_THINK_RE = re.compile(r"<(?:think|thought)>[\s\S]*?</(?:think|thought)>", flags=re.IGNORECASE)
_MAS_EXPR_RE = re.compile(r"\[e:([a-zA-Z0-9_]+)\]", flags=re.IGNORECASE)
_MAS_BRACKET_TAGS_RE = re.compile(
    r"\[(?:e|action|trigger|topic):[^\]]*\]|\[(?:ask_input|await_input|ask_player)\]",
    flags=re.IGNORECASE,
)
_FISH_NATIVE_TAG_RE = re.compile(r"^\[[a-zA-Z][a-zA-Z0-9_ -]{0,30}\]$")
_LEADING_FISH_TAG_RE = re.compile(r"^\[[a-zA-Z][a-zA-Z0-9_ -]{0,30}\]\s*")


class VoiceError(Exception):
    """Base error for voice subsystem failures."""


class VoiceSilentModeError(VoiceError):
    """Raised when TTS synthesis is skipped because Silent Mode is active."""


class VoiceUnavailableError(VoiceError):
    """Raised when a TTS or STT backend is not configured or unreachable."""


class VoiceInputError(VoiceError):
    """Raised when input text or audio bytes are empty or malformed."""


class VoiceSynthesisError(VoiceError):
    """Raised when the upstream TTS service returns a non-200 or invalid response."""

    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


def load_sprite_emotion_map(emotions_file: Optional[Path] = None) -> Dict[str, str]:
    """Load MAS sprite code -> emotion category index from emotions.json."""
    path = Path(emotions_file) if emotions_file else DEFAULT_EMOTIONS_FILE
    if not path.exists():
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception as exc:
        logger.warning("Failed to load MAS emotions file %s: %s", path, exc)
        return {}

    mapping: Dict[str, str] = {}
    categories = data.get("categories", {})
    if isinstance(categories, dict):
        for cat_name, items in categories.items():
            if not isinstance(items, list):
                continue
            cat_key = str(cat_name).strip().lower()
            for item in items:
                if isinstance(item, dict) and item.get("code"):
                    mapping[str(item["code"]).strip().lower()] = cat_key
    return mapping


def extract_mas_expression_code(text: str) -> Optional[str]:
    """Return the first MAS [e:code] sprite code found in text, if any."""
    if not text:
        return None
    match = _MAS_EXPR_RE.search(text)
    if not match:
        return None
    return match.group(1).strip().lower()


from backend.voice.speech_preprocessor import to_speech_text


def strip_mas_tags(text: str) -> str:
    """Strip MAS control/expression tags and preprocess symbols/numbers for Russian TTS."""
    if not text:
        return ""
    cleaned = _THINK_RE.sub("", text)
    cleaned = _MAS_BRACKET_TAGS_RE.sub("", cleaned)
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\s*\n\s*", " ", cleaned)
    return to_speech_text(cleaned.strip())


def resolve_emotion_tag(
    emotion: Optional[str] = "smile",
    text: Optional[str] = None,
    sprite_map: Optional[Dict[str, str]] = None,
) -> Tuple[str, str]:
    """
    Resolve a MAS emotion name, [e:code], or sprite code into (normalized_emotion, fish_tag).

    If `emotion` is omitted/default ("smile"/"auto") and `text` contains an inline
    `[e:code]` tag, the sprite code in `text` is mapped to its MAS category first.
    """
    codes = sprite_map if sprite_map is not None else {}
    raw_emotion = (emotion or "").strip()

    # Preserve an already-formatted Fish Audio native tag (e.g. "[excited]").
    if raw_emotion and ":" not in raw_emotion and _FISH_NATIVE_TAG_RE.match(raw_emotion):
        tag_name = raw_emotion[1:-1].strip().lower()
        return tag_name, raw_emotion

    candidate: Optional[str] = None

    # Handle explicit [e:code] passed inside `emotion`.
    if raw_emotion:
        expr_in_emotion = extract_mas_expression_code(raw_emotion)
        if expr_in_emotion:
            candidate = codes.get(expr_in_emotion, "smile")
        elif raw_emotion.lower() in codes:
            candidate = codes[raw_emotion.lower()]
        elif raw_emotion.lower() not in ("auto", "default"):
            candidate = raw_emotion.lower()

    # If emotion was default/unset and text embeds [e:code], prefer the inline sprite emotion.
    if text and (candidate is None or candidate == "smile"):
        expr_in_text = extract_mas_expression_code(text)
        if expr_in_text and expr_in_text in codes:
            candidate = codes[expr_in_text]

    normalized = candidate or "smile"
    if normalized in MAS_EMOTION_TO_FISH_TAG:
        return normalized, MAS_EMOTION_TO_FISH_TAG[normalized]
    return normalized, "[warmly]"


def format_fish_audio_text(
    text: str,
    emotion: Optional[str] = "smile",
    sprite_map: Optional[Dict[str, str]] = None,
) -> Tuple[str, str, str, str]:
    """
    Prepare text for Fish Audio TTS.

    Returns (tagged_text, clean_text, normalized_emotion, fish_tag).
    """
    normalized_emotion, fish_tag = resolve_emotion_tag(
        emotion=emotion,
        text=text,
        sprite_map=sprite_map,
    )
    clean_text = strip_mas_tags(text)
    if not clean_text:
        return "", "", normalized_emotion, fish_tag

    if fish_tag and not _LEADING_FISH_TAG_RE.match(clean_text):
        tagged_text = f"{fish_tag} {clean_text}"
    else:
        tagged_text = clean_text
    return tagged_text, clean_text, normalized_emotion, fish_tag


def _parse_bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _audio_mime_for_filename(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    if ext == ".mp3":
        return "audio/mpeg"
    if ext == ".ogg":
        return "audio/ogg"
    if ext == ".webm":
        return "audio/webm"
    if ext == ".flac":
        return "audio/flac"
    if ext == ".m4a":
        return "audio/mp4"
    return "audio/wav"


class _BatchClip:
    """In-flight or completed batch-prefetched TTS audio clip."""

    __slots__ = ("clip_id", "text", "emotion", "done_event", "audio", "error", "created_at", "in_progress")

    def __init__(self, clip_id: str, text: str, emotion: str) -> None:
        self.clip_id = clip_id
        self.text = text
        self.emotion = emotion
        self.done_event = asyncio.Event()
        self.audio: Optional[bytes] = None
        self.error: Optional[str] = None
        self.created_at: float = time.time()
        self.in_progress: bool = False


class VoiceService:
    """
    Manages Monika's voice synthesis (Fish Audio TTS), Silent Mode state,
    bounded in-memory LRU audio cache, batch prefetch queue, and STT transcription adapters.
    """

    def __init__(
        self,
        fish_audio_url: str = DEFAULT_FISH_AUDIO_URL,
        fallback_tts_url: Optional[str] = None,
        reference_id: Optional[str] = None,
        timeout_seconds: float = 30.0,
        silent_mode: bool = False,
        prefetch_mode: str = "first_then_bg",
        max_cache_entries: int = 32,
        stt_url: Optional[str] = None,
        stt_api_key: Optional[str] = None,
        stt_model: str = "whisper-1",
        stt_timeout_seconds: float = 45.0,
        whisper_model_size: str = "base",
        whisper_device: str = "auto",
        max_stt_bytes: int = 10_000_000,
        emotions_file: Optional[Path] = None,
        state_file: Optional[Path] = None,
        http_client_factory: Optional[Callable[..., httpx.AsyncClient]] = None,
        salute_auth_key: Optional[str] = None,
        salute_scope: str = "SALUTE_SPEECH_PERS",
        stt_pc_url: Optional[str] = None,
        stt_server_url: Optional[str] = None,
        stt_connect_timeout: float = 2.5,
        stt_providers_file: Optional[Path] = None,
        wake_word: str = "моника",
    ) -> None:
        self.fish_audio_url = (fish_audio_url or DEFAULT_FISH_AUDIO_URL).strip()
        self.fallback_tts_url = (
            fallback_tts_url.strip()
            if isinstance(fallback_tts_url, str) and fallback_tts_url.strip()
            else None
        )
        self.default_reference_id = reference_id.strip() if isinstance(reference_id, str) and reference_id.strip() else None
        self.timeout_seconds = max(1.0, float(timeout_seconds))
        self.max_cache_entries = max(0, int(max_cache_entries))
        self.prefetch_mode = (
            prefetch_mode.strip().lower()
            if isinstance(prefetch_mode, str) and prefetch_mode.strip().lower() in ("first_then_bg", "all_blocking", "bg_all", "off")
            else "first_then_bg"
        )
        self._stt_url = stt_url.strip() if isinstance(stt_url, str) else None
        self._stt_api_key = stt_api_key.strip() if isinstance(stt_api_key, str) else None
        self.stt_model = (stt_model or "whisper-1").strip()
        self.stt_timeout_seconds = max(1.0, float(stt_timeout_seconds))
        self.whisper_model_size = whisper_model_size
        self.whisper_device = whisper_device
        self.max_stt_bytes = max(1024, int(max_stt_bytes))
        self._state_file = Path(state_file) if state_file else None
        self._http_client_factory = http_client_factory

        self._sprite_map: Dict[str, str] = load_sprite_emotion_map(emotions_file)
        self._cache: OrderedDict[Tuple[str, str, str], bytes] = OrderedDict()
        self._batch_clips: OrderedDict[str, _BatchClip] = OrderedDict()
        self._batch_max_clips: int = 64
        self._batch_ttl_seconds: float = 300.0
        self._batch_tasks: set = set()
        self._primary_unhealthy_until: float = 0.0
        self.cache_hits: int = 0
        self.cache_misses: int = 0
        self._whisper_model: Any = None
        self._mas_inbox: deque = deque(maxlen=20)
        self.wake_word: str = (wake_word or "моника").strip() or "моника"

        self._silent_mode: bool = bool(silent_mode)
        if self._state_file is not None:
            self._load_persisted_state()

        self.stt_cascade = STTCascade(
            providers_file=stt_providers_file,
            salute_auth_key=salute_auth_key,
            salute_scope=salute_scope,
            pc_stt_url=stt_pc_url,
            server_stt_url=stt_server_url,
            custom_http_url=self._effective_stt_url(),
            custom_http_api_key=self._effective_stt_api_key(),
            custom_http_model=self.stt_model,
            connect_timeout=stt_connect_timeout,
            timeout_seconds=self.stt_timeout_seconds,
            faster_whisper_fn=lambda b, l: self._transcribe_faster_whisper(b, l),
            has_faster_whisper_fn=lambda: self._has_faster_whisper(),
            http_client_factory=self._cascade_http_client,
            allow_env_override=(self._stt_url is None),
        )

    @classmethod
    def from_config(cls, cfg: Any) -> "VoiceService":
        """Build VoiceService from AppConfig (with env overrides)."""
        voice_cfg = getattr(cfg, "voice", None)
        fish_url = (
            os.getenv("FISH_AUDIO_URL")
            or getattr(voice_cfg, "fish_audio_url", None)
            or DEFAULT_FISH_AUDIO_URL
        )
        fallback_url = (
            os.getenv("MONIKA_FALLBACK_TTS_URL")
            or getattr(voice_cfg, "fallback_tts_url", None)
        )
        ref_id = os.getenv("FISH_AUDIO_REFERENCE_ID") or getattr(voice_cfg, "reference_id", None)
        timeout = getattr(voice_cfg, "timeout_seconds", 30.0)
        cfg_silent = bool(getattr(voice_cfg, "silent_mode", False))
        silent = _parse_bool_env("MONIKA_VOICE_SILENT_MODE", cfg_silent)
        prefetch = (
            os.getenv("MONIKA_TTS_PREFETCH_MODE")
            or getattr(voice_cfg, "prefetch_mode", None)
            or "first_then_bg"
        )
        max_cache = getattr(voice_cfg, "max_cache_entries", 32)
        stt_url = getattr(voice_cfg, "stt_url", None)
        stt_api_key = getattr(voice_cfg, "stt_api_key", None)
        stt_model = getattr(voice_cfg, "stt_model", "whisper-1")
        state_file = getattr(voice_cfg, "state_file", None)

        salute_auth_key = os.getenv("SALUTE_SPEECH_AUTH_KEY") or getattr(voice_cfg, "salute_auth_key", "")
        salute_scope = os.getenv("SALUTE_SPEECH_SCOPE") or getattr(voice_cfg, "salute_scope", "SALUTE_SPEECH_PERS")
        stt_pc_url = os.getenv("MONIKA_STT_PC_URL") or getattr(voice_cfg, "stt_pc_url", "")
        stt_server_url = os.getenv("MONIKA_STT_SERVER_URL") or getattr(voice_cfg, "stt_server_url", "")
        stt_connect_timeout = float(getattr(voice_cfg, "stt_connect_timeout", 2.5))
        stt_timeout_seconds = float(getattr(voice_cfg, "stt_timeout_seconds", 20.0))
        stt_providers_file = getattr(voice_cfg, "stt_providers_file", None)
        wake_word = getattr(voice_cfg, "wake_word_default", "моника") or "моника"

        return cls(
            fish_audio_url=fish_url,
            fallback_tts_url=fallback_url,
            reference_id=ref_id,
            timeout_seconds=timeout,
            silent_mode=silent,
            prefetch_mode=prefetch,
            max_cache_entries=max_cache,
            stt_url=stt_url,
            stt_api_key=stt_api_key,
            stt_model=stt_model,
            stt_timeout_seconds=stt_timeout_seconds,
            state_file=Path(state_file) if state_file else None,
            salute_auth_key=salute_auth_key,
            salute_scope=salute_scope,
            stt_pc_url=stt_pc_url,
            stt_server_url=stt_server_url,
            stt_connect_timeout=stt_connect_timeout,
            stt_providers_file=Path(stt_providers_file) if stt_providers_file else None,
            wake_word=wake_word,
        )

    # --- Silent Mode state ---------------------------------------------

    @property
    def silent_mode(self) -> bool:
        return self._silent_mode

    @silent_mode.setter
    def silent_mode(self, enabled: bool) -> None:
        self.set_silent_mode(enabled)

    def set_silent_mode(self, enabled: bool) -> bool:
        self._silent_mode = bool(enabled)
        self._persist_state()
        try:
            from backend.security.action_log import log_action

            log_action("voice", "voice.silent_mode", actor="player", details={"silent_mode": self._silent_mode})
        except Exception:
            pass
        return self._silent_mode

    def toggle_silent_mode(self) -> bool:
        return self.set_silent_mode(not self._silent_mode)

    def _load_persisted_state(self) -> None:
        if self._state_file is None or not self._state_file.exists():
            return
        try:
            with open(self._state_file, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                if isinstance(data.get("silent_mode"), bool):
                    self._silent_mode = data["silent_mode"]
                ww = str(data.get("wake_word") or "").strip()
                if ww:
                    self.wake_word = ww
        except Exception as exc:
            logger.warning("Failed to load voice state file %s: %s", self._state_file, exc)

    def _persist_state(self) -> None:
        if self._state_file is None:
            return
        try:
            self._state_file.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self._state_file.with_suffix(".tmp")
            with open(tmp_path, "w", encoding="utf-8") as fh:
                json.dump({"silent_mode": self._silent_mode, "wake_word": self.wake_word}, fh, ensure_ascii=False)
            tmp_path.replace(self._state_file)
        except Exception as exc:
            logger.warning("Failed to persist voice state file %s: %s", self._state_file, exc)

    def set_wake_word(self, word: str) -> str:
        clean = (word or "").strip()
        if not clean:
            clean = "моника"
        self.wake_word = clean
        self._persist_state()
        return self.wake_word

    def enqueue_mas_inbox(self, item: Dict[str, Any]) -> Dict[str, Any]:
        entry = {
            "id": str(item.get("id") or uuid.uuid4().hex[:10]),
            "user_text": str(item.get("user_text") or "").strip(),
            "reply": str(item.get("reply") or ""),
            "emotion": str(item.get("emotion") or "smile"),
            "segments": item.get("segments") if isinstance(item.get("segments"), list) else [],
            "draft_only": bool(item.get("draft_only", False)),
            "ts": float(item.get("ts") or time.time()),
        }
        self._mas_inbox.append(entry)
        return entry

    def pop_mas_inbox(self) -> List[Dict[str, Any]]:
        items = list(self._mas_inbox)
        self._mas_inbox.clear()
        return items

    # --- Cache helpers -------------------------------------------------

    @property
    def cache_entries(self) -> int:
        return len(self._cache)

    def clear_cache(self) -> None:
        self._cache.clear()

    def _cache_get(self, key: Tuple[str, str, str]) -> Optional[bytes]:
        if self.max_cache_entries <= 0:
            return None
        audio = self._cache.get(key)
        if audio is None:
            return None
        self._cache.move_to_end(key)
        self.cache_hits += 1
        return audio

    def _cache_put(self, key: Tuple[str, str, str], audio: bytes) -> None:
        if self.max_cache_entries <= 0:
            return
        self._cache[key] = audio
        self._cache.move_to_end(key)
        while len(self._cache) > self.max_cache_entries:
            self._cache.popitem(last=False)

    # --- HTTP client factory -------------------------------------------

    def _build_client(self, timeout: float, trust_env: bool = False) -> httpx.AsyncClient:
        if self._http_client_factory is not None:
            return self._http_client_factory(timeout=timeout, trust_env=trust_env)
        return httpx.AsyncClient(timeout=timeout, trust_env=trust_env)

    def _cascade_http_client(self, **kwargs: Any) -> httpx.AsyncClient:
        if self._http_client_factory is not None:
            return self._http_client_factory(**kwargs)
        return httpx.AsyncClient(**kwargs)

    # --- TTS (Fish Audio) ----------------------------------------------

    def prepare_tts_input(
        self,
        text: str,
        emotion: Optional[str] = "smile",
    ) -> Tuple[str, str, str, str]:
        """Format text with Fish Audio emotion tag and stripped MAS tags."""
        return format_fish_audio_text(text=text, emotion=emotion, sprite_map=self._sprite_map)

    async def _synthesize_via_gradio(
        self,
        client: httpx.AsyncClient,
        tagged_text: str,
        reference_id: Optional[str],
    ) -> bytes:
        """Fallback adapter for Fish Speech Gradio WebUI (/gradio_api/call/partial)."""
        parsed = urlsplit(self.fish_audio_url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        call_url = f"{origin}/gradio_api/call/partial"
        gradio_payload = {
            "data": [
                tagged_text,
                reference_id or "",
                None,
                "",
                0,
                300,
                0.8,
                1.1,
                0.8,
                0,
                "on",
            ]
        }
        call_resp = await client.post(call_url, json=gradio_payload)
        if call_resp.status_code != 200:
            raise VoiceSynthesisError(
                f"Fish Audio Gradio returned HTTP {call_resp.status_code}",
                status_code=call_resp.status_code,
            )
        event_id = (call_resp.json() or {}).get("event_id")
        if not event_id:
            raise VoiceSynthesisError("Fish Audio Gradio did not return event_id", status_code=502)

        sse_resp = await client.get(f"{call_url}/{event_id}")
        if sse_resp.status_code != 200:
            raise VoiceSynthesisError(
                f"Fish Audio Gradio SSE returned HTTP {sse_resp.status_code}",
                status_code=sse_resp.status_code,
            )

        audio_url: Optional[str] = None
        last_event = ""
        for raw_line in sse_resp.text.splitlines():
            line = raw_line.strip()
            if line.startswith("event:"):
                last_event = line.split(":", 1)[1].strip()
            elif line.startswith("data:") and last_event == "complete":
                data_str = line.split(":", 1)[1].strip()
                try:
                    parsed_data = json.loads(data_str)
                except ValueError:
                    continue
                if isinstance(parsed_data, list) and parsed_data:
                    first = parsed_data[0]
                    if isinstance(first, dict):
                        if first.get("url"):
                            audio_url = str(first["url"])
                        elif first.get("path"):
                            audio_url = f"{origin}/gradio_api/file={first['path']}"
        if not audio_url:
            raise VoiceSynthesisError("Fish Audio Gradio completed without audio URL", status_code=502)

        if audio_url.startswith("/"):
            audio_url = f"{origin}{audio_url}"
        file_resp = await client.get(audio_url)
        if file_resp.status_code != 200 or not file_resp.content:
            raise VoiceSynthesisError(
                f"Fish Audio Gradio audio download failed (HTTP {file_resp.status_code})",
                status_code=file_resp.status_code,
            )
        return file_resp.content

    async def synthesize_with_meta(
        self,
        text: str,
        emotion: Optional[str] = "smile",
        reference_id: Optional[str] = None,
        force: bool = False,
    ) -> Dict[str, Any]:
        """
        Synthesize speech with metadata.

        When `silent_mode=True` and `force=False`, returns a clean skipped indicator
        (`{"skipped": True, "reason": "silent_mode", "audio": None, ...}`) without
        calling any external TTS endpoint.
        """
        tagged_text, clean_text, norm_emotion, fish_tag = self.prepare_tts_input(text, emotion)
        effective_ref = (
            reference_id.strip()
            if isinstance(reference_id, str) and reference_id.strip()
            else self.default_reference_id
        )

        if self._silent_mode and not force:
            return {
                "skipped": True,
                "reason": "silent_mode",
                "audio": None,
                "cached": False,
                "clean_text": clean_text,
                "tagged_text": tagged_text,
                "emotion": norm_emotion,
                "fish_tag": fish_tag,
                "reference_id": effective_ref,
            }

        if not clean_text:
            raise VoiceInputError("Text for voice synthesis is empty after tag cleanup.")

        cache_key = (clean_text, norm_emotion, effective_ref or "")
        cached_audio = self._cache_get(cache_key)
        if cached_audio is not None:
            return {
                "skipped": False,
                "reason": None,
                "audio": cached_audio,
                "cached": True,
                "clean_text": clean_text,
                "tagged_text": tagged_text,
                "emotion": norm_emotion,
                "fish_tag": fish_tag,
                "reference_id": effective_ref,
            }

        self.cache_misses += 1
        payload: Dict[str, Any] = {
            "text": tagged_text,
            "reference_id": effective_ref,
            "emotion": norm_emotion,
            "format": "wav",
        }

        audio_bytes: bytes = b""
        has_fallback = bool(self.fallback_tts_url and self.fallback_tts_url != self.fish_audio_url)
        skip_primary = has_fallback and (time.monotonic() < self._primary_unhealthy_until)
        candidates = [] if skip_primary else [self.fish_audio_url]
        if has_fallback and self.fallback_tts_url is not None:
            candidates.append(self.fallback_tts_url)

        last_exc: Optional[Exception] = None
        req_timeout: Any = (
            httpx.Timeout(max(self.timeout_seconds, 120.0), connect=3.0)
            if self._http_client_factory is None
            else max(self.timeout_seconds, 120.0)
        )

        for idx, tts_url in enumerate(candidates):
            is_last = idx == len(candidates) - 1
            is_primary = (tts_url == self.fish_audio_url)
            try:
                async with self._build_client(timeout=req_timeout, trust_env=False) as client:
                    response = await client.post(tts_url, json=payload)
                    if response.status_code == 200:
                        audio_bytes = response.content
                    elif response.status_code == 404 and is_primary:
                        audio_bytes = await self._synthesize_via_gradio(client, tagged_text, effective_ref)
                    else:
                        logger.warning("TTS returned HTTP %s from %s", response.status_code, tts_url)
                        err = VoiceSynthesisError(
                            f"TTS returned HTTP {response.status_code}",
                            status_code=response.status_code,
                        )
                        if not is_last and response.status_code >= 500:
                            last_exc = err
                            if is_primary:
                                self._primary_unhealthy_until = time.monotonic() + 60.0
                            logger.info("Falling back to secondary TTS endpoint %s", candidates[idx + 1])
                            continue
                        raise err
                if audio_bytes:
                    if is_primary:
                        self._primary_unhealthy_until = 0.0
                    break
            except VoiceSynthesisError as exc:
                if not is_last and exc.status_code >= 500:
                    last_exc = exc
                    if is_primary:
                        self._primary_unhealthy_until = time.monotonic() + 60.0
                    logger.info("Primary TTS error (%s), trying fallback %s", exc, candidates[idx + 1])
                    continue
                raise
            except httpx.HTTPError as exc:
                logger.warning("TTS unreachable at %s: %s", tts_url, exc)
                last_exc = VoiceUnavailableError(f"Voice synthesis service unreachable at {tts_url}")
                if not is_last:
                    if is_primary:
                        self._primary_unhealthy_until = time.monotonic() + 60.0
                    logger.info("Falling back to secondary TTS endpoint %s", candidates[idx + 1])
                    continue
                raise last_exc from exc

        if not audio_bytes:
            if isinstance(last_exc, VoiceError):
                raise last_exc
            raise VoiceSynthesisError("TTS returned empty audio response", status_code=502)

        self._cache_put(cache_key, audio_bytes)
        return {
            "skipped": False,
            "reason": None,
            "audio": audio_bytes,
            "cached": False,
            "clean_text": clean_text,
            "tagged_text": tagged_text,
            "emotion": norm_emotion,
            "fish_tag": fish_tag,
            "reference_id": effective_ref,
        }

    async def synthesize(
        self,
        text: str,
        emotion: Optional[str] = "smile",
        reference_id: Optional[str] = None,
        force: bool = False,
    ) -> bytes:
        """
        Synthesize speech and return WAV audio bytes.

        Raises `VoiceSilentModeError` when `silent_mode=True` and `force=False`.
        """
        result = await self.synthesize_with_meta(
            text=text,
            emotion=emotion,
            reference_id=reference_id,
            force=force,
        )
        if result["skipped"]:
            try:
                from backend.security.action_log import log_action

                log_action("voice", "voice.synthesize.skipped", status="skipped", actor="monika", details={"reason": "silent_mode"})
            except Exception:
                pass
            raise VoiceSilentModeError("Voice synthesis skipped: Silent Mode is enabled.")
        try:
            from backend.security.action_log import log_action

            log_action(
                "voice",
                "voice.cache_hit" if result.get("cached") else "voice.synthesize",
                actor="monika",
                details={"emotion": emotion, "cached": bool(result.get("cached")), "bytes": len(result["audio"])},
            )
        except Exception:
            pass
        return result["audio"]

    # --- STT (faster-whisper / HTTP Whisper) ---------------------------

    def _effective_stt_url(self) -> str:
        if self._stt_url is not None:
            return self._stt_url
        return os.getenv("MONIKA_STT_URL", "").strip()

    def _effective_stt_api_key(self) -> str:
        if self._stt_api_key is not None:
            return self._stt_api_key
        return os.getenv("MONIKA_STT_API_KEY", "").strip()

    @staticmethod
    def _has_faster_whisper() -> bool:
        try:
            return importlib.util.find_spec("faster_whisper") is not None
        except Exception:
            return False

    def detect_stt_backend(self) -> str:
        """Return active STT backend identifier: 'salute', 'http', 'faster-whisper', or 'unavailable'."""
        profiles = self.stt_cascade._effective_profiles()
        if not profiles:
            return "unavailable"
        first_kind = profiles[0].kind
        if first_kind == "salute":
            return "salute"
        if first_kind == "openai_http":
            return "http"
        if first_kind == "faster_whisper":
            return "faster-whisper"
        return "unavailable"

    async def transcribe(
        self,
        audio_bytes: bytes,
        filename: str = "audio.wav",
        language: str = "ru",
    ) -> Dict[str, Any]:
        """
        Transcribe audio bytes into text via STTCascade (SaluteSpeech -> LAN GigaAM-v2 -> HTTP Whisper -> faster-whisper).

        Raises `VoiceInputError` for empty/oversized input and `VoiceUnavailableError`
        when no STT backend is available or reachable.
        """
        if not audio_bytes:
            raise VoiceInputError("Audio payload is empty.")
        if len(audio_bytes) > self.max_stt_bytes:
            raise VoiceInputError(
                f"Audio payload exceeds max size ({len(audio_bytes)} > {self.max_stt_bytes} bytes)."
            )

        safe_filename = Path(filename or "audio.wav").name or "audio.wav"
        lang = (language or "ru").strip() or "ru"

        try:
            out = await self.stt_cascade.transcribe(
                audio_bytes=audio_bytes,
                filename=safe_filename,
                language=lang,
            )
            try:
                from backend.security.action_log import log_action

                log_action(
                    "voice",
                    "voice.transcribe",
                    actor="player",
                    details={
                        "backend": out.get("backend"),
                        "tier": out.get("tier"),
                        "bytes": len(audio_bytes),
                        "language": lang,
                    },
                )
            except Exception:
                pass
            return out
        except Exception as exc:
            try:
                from backend.security.action_log import log_action

                log_action("voice", "voice.transcribe", status="error", actor="player", details={"reason": str(exc)})
            except Exception:
                pass
            raise VoiceUnavailableError(
                f"STT backend is unavailable or failed: {exc}"
            ) from exc

    async def _transcribe_http(
        self,
        stt_url: str,
        audio_bytes: bytes,
        filename: str,
        language: str,
    ) -> Dict[str, Any]:
        headers: Dict[str, str] = {}
        api_key = self._effective_stt_api_key()
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        mime = _audio_mime_for_filename(filename)
        files = {"file": (filename, audio_bytes, mime)}
        data = {"model": self.stt_model, "language": language}

        try:
            async with self._build_client(timeout=self.stt_timeout_seconds, trust_env=False) as client:
                response = await client.post(stt_url, headers=headers, files=files, data=data)
        except httpx.HTTPError as exc:
            logger.warning("HTTP STT endpoint unreachable at %s: %s", stt_url, exc)
            raise VoiceUnavailableError(f"STT endpoint unreachable at {stt_url}") from exc

        if response.status_code != 200:
            raise VoiceUnavailableError(
                f"STT endpoint returned HTTP {response.status_code}"
            )

        content_type = response.headers.get("content-type", "")
        if "application/json" in content_type.lower():
            payload = response.json()
            text = str(payload.get("text", "")).strip()
            detected_lang = str(payload.get("language") or language)
        else:
            try:
                payload = response.json()
                text = str(payload.get("text", "")).strip()
                detected_lang = str(payload.get("language") or language)
            except Exception:
                text = response.text.strip()
                detected_lang = language

        return {
            "text": text,
            "language": detected_lang,
            "backend": "http",
            "model": self.stt_model,
        }

    async def _transcribe_faster_whisper(
        self,
        audio_bytes: bytes,
        language: str,
    ) -> Dict[str, Any]:
        def _run_local() -> Dict[str, Any]:
            from faster_whisper import WhisperModel  # type: ignore[import-not-found]

            if self._whisper_model is None:
                self._whisper_model = WhisperModel(
                    self.whisper_model_size,
                    device=self.whisper_device,
                )
            segments_iter, info = self._whisper_model.transcribe(
                io.BytesIO(audio_bytes),
                language=language,
            )
            parts = []
            for seg in segments_iter:
                seg_text = getattr(seg, "text", "")
                if seg_text:
                    parts.append(str(seg_text).strip())
            detected = getattr(info, "language", None) or language
            return {
                "text": " ".join(parts).strip(),
                "language": str(detected),
                "backend": "faster-whisper",
                "model": self.whisper_model_size,
            }

        try:
            return await asyncio.to_thread(_run_local)
        except Exception as exc:
            logger.warning("Local faster-whisper transcription failed: %s", exc)
            raise VoiceUnavailableError(f"Local faster-whisper failed: {exc}") from exc

    # --- Health check --------------------------------------------------

    def _health_probe_urls(self, target_url: Optional[str] = None) -> Tuple[str, str]:
        url = target_url or self.fish_audio_url
        parsed = urlsplit(url)
        if parsed.scheme and parsed.netloc:
            origin = f"{parsed.scheme}://{parsed.netloc}"
            return f"{origin}/v1/health", f"{origin}/"
        base = url.rstrip("/")
        return f"{base}/health", base

    async def _probe_tts_endpoint(self, target_url: str, probe_timeout: float) -> bool:
        primary_probe, fallback_probe = self._health_probe_urls(target_url)
        try:
            async with self._build_client(timeout=probe_timeout, trust_env=False) as client:
                resp = await client.get(primary_probe)
                if resp.status_code < 500 and resp.status_code != 404:
                    return True
                if resp.status_code == 404 and fallback_probe != primary_probe:
                    resp2 = await client.get(fallback_probe)
                    return resp2.status_code < 500
        except Exception:
            return False
        return False

    async def check_health(self) -> Dict[str, Any]:
        """Probe primary and fallback TTS availability and summarize voice subsystem state."""
        probe_timeout = min(2.5, self.timeout_seconds)
        primary_ok = await self._probe_tts_endpoint(self.fish_audio_url, probe_timeout)
        fallback_ok = False
        if not primary_ok and self.fallback_tts_url and self.fallback_tts_url != self.fish_audio_url:
            fallback_ok = await self._probe_tts_endpoint(self.fallback_tts_url, probe_timeout)

        tts_available = primary_ok or fallback_ok
        active_tier = "primary" if primary_ok else ("fallback" if fallback_ok else "offline")
        stt_tiers = await self.stt_cascade.probe_tiers()

        return {
            "silent_mode": self._silent_mode,
            "prefetch_mode": self.prefetch_mode,
            "tts_url": self.fish_audio_url,
            "fallback_tts_url": self.fallback_tts_url,
            "tts_active_tier": active_tier,
            "tts_available": tts_available,
            "stt_backend": self.detect_stt_backend(),
            "stt_tiers": stt_tiers,
            "wake_word": self.wake_word,
            "mas_inbox_pending": len(self._mas_inbox),
            "cache_entries": len(self._cache),
            "cache_max_entries": self.max_cache_entries,
            "batch_clips_entries": len(self._batch_clips),
            "reference_id": self.default_reference_id,
        }

    # --- Batch TTS Prefetch (Plan 1) -----------------------------------

    def _prune_batch_clips(self) -> None:
        now = time.time()
        expired = [
            cid
            for cid, clip in self._batch_clips.items()
            if clip.done_event.is_set() and (now - clip.created_at) > self._batch_ttl_seconds
        ]
        for cid in expired:
            self._batch_clips.pop(cid, None)
        while len(self._batch_clips) > self._batch_max_clips:
            self._batch_clips.popitem(last=False)

    async def _synthesize_batch_clip(self, clip: _BatchClip, force: bool = False) -> None:
        clip.in_progress = True
        try:
            res = await self.synthesize_with_meta(
                text=clip.text,
                emotion=clip.emotion,
                force=force,
            )
            if res.get("skipped"):
                clip.error = "silent_mode"
            else:
                clip.audio = res.get("audio")
        except Exception as exc:
            clip.error = str(exc)
            logger.debug("Batch clip %s synthesis failed: %s", clip.clip_id, exc)
        finally:
            clip.in_progress = False
            clip.done_event.set()

    async def start_batch_prefetch(
        self,
        segments: List[Dict[str, Any]],
        mode: Optional[str] = None,
        status_callback: Optional[Callable[[str], None]] = None,
        force: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        Запускает пакетную предгенерацию озвучки для списка диалоговых окон.
        Режимы:
        - 'off': ничего не делает.
        - 'first_then_bg': ждёт готовности 1-го окна (не отменяя задачу на GPU), остальные 2..N синтезирует в фоне.
        - 'bg_all': ставит все окна 1..N в последовательную фоновую очередь без блокировки POST /api/chat.
        - 'all_blocking': последовательно ждёт готовности всех окон, обновляя статус 'озвучивает реплику i/N...'.
        """
        effective_mode = (mode or self.prefetch_mode or "first_then_bg").strip().lower()
        if effective_mode == "async_all":
            effective_mode = "bg_all"
        if effective_mode not in ("first_then_bg", "all_blocking", "bg_all", "off"):
            effective_mode = self.prefetch_mode

        if effective_mode == "off" or not segments:
            return segments
        if self._silent_mode and not force:
            return segments

        self._prune_batch_clips()
        clips: List[_BatchClip] = []
        for seg in segments:
            if not isinstance(seg, dict):
                continue
            txt = str(seg.get("text") or "").strip()
            if not txt:
                continue
            expr = str(seg.get("expression") or "smile")
            clip_id = uuid.uuid4().hex[:16]
            clip = _BatchClip(clip_id=clip_id, text=txt, emotion=expr)
            self._batch_clips[clip_id] = clip
            seg["audio_id"] = clip_id
            clips.append(clip)

        if not clips:
            return segments

        total = len(clips)

        async def _run_sequence(target_clips: List[_BatchClip], start_idx: int, *, report_status: bool = True) -> None:
            for offset, c in enumerate(target_clips):
                idx = start_idx + offset
                if report_status and status_callback is not None:
                    try:
                        status_callback(f"озвучивает реплику {idx + 1}/{total}...")
                    except Exception:
                        pass
                await self._synthesize_batch_clip(c, force=force)

        if effective_mode == "all_blocking":
            await _run_sequence(clips, 0, report_status=True)
            return segments

        if effective_mode == "bg_all":
            bg_task = asyncio.create_task(_run_sequence(clips, 0, report_status=False))
            self._batch_tasks.add(bg_task)
            bg_task.add_done_callback(self._batch_tasks.discard)
            return segments

        # first_then_bg: ждём 1-е окно (не отменяя GPU-задачу по таймауту), остальные — в фоне
        if status_callback is not None:
            try:
                status_callback(f"подбирает голос (1/{total})...")
            except Exception:
                pass
        first_task = asyncio.create_task(self._synthesize_batch_clip(clips[0], force=force))
        self._batch_tasks.add(first_task)
        first_task.add_done_callback(self._batch_tasks.discard)
        try:
            await asyncio.wait_for(
                asyncio.shield(first_task),
                timeout=min(self.timeout_seconds, 25.0),
            )
        except asyncio.TimeoutError:
            logger.warning("First batch TTS clip still running at 25s; continuing remaining clips after it finishes")

        if len(clips) > 1:
            async def _run_remaining() -> None:
                if not first_task.done():
                    try:
                        await first_task
                    except Exception:
                        pass
                await _run_sequence(clips[1:], 1, report_status=False)

            bg_task = asyncio.create_task(_run_remaining())
            self._batch_tasks.add(bg_task)
            bg_task.add_done_callback(self._batch_tasks.discard)

        return segments

    async def get_batch_status(
        self,
        clip_ids: List[str],
        wait_timeout: float = 0.0,
    ) -> Dict[str, Any]:
        """Возвращает агрегированный статус готовности пакетных клипов и опционально ждёт следующего события."""
        self._prune_batch_clips()
        ordered_ids = [cid.strip() for cid in clip_ids if isinstance(cid, str) and cid.strip()]
        if wait_timeout > 0.0 and ordered_ids:
            pending_clips = [
                self._batch_clips[cid]
                for cid in ordered_ids
                if cid in self._batch_clips and not self._batch_clips[cid].done_event.is_set()
            ]
            if pending_clips:
                waiters = [asyncio.create_task(c.done_event.wait()) for c in pending_clips]
                try:
                    await asyncio.wait(waiters, timeout=min(float(wait_timeout), 15.0), return_when=asyncio.FIRST_COMPLETED)
                finally:
                    for w in waiters:
                        if not w.done():
                            w.cancel()

        total = len(ordered_ids)
        done = 0
        ready = 0
        failed = 0
        unknown = 0
        active_idx: Optional[int] = None
        clips_meta: List[Dict[str, Any]] = []

        for idx, cid in enumerate(ordered_ids, start=1):
            clip = self._batch_clips.get(cid)
            if clip is None:
                unknown += 1
                done += 1
                clips_meta.append({"id": cid, "status": "not_found"})
                continue
            if not clip.done_event.is_set():
                if clip.in_progress and active_idx is None:
                    active_idx = idx
                clips_meta.append({"id": cid, "status": "synthesizing" if clip.in_progress else "pending"})
            elif clip.audio is not None:
                ready += 1
                done += 1
                clips_meta.append({"id": cid, "status": "ready"})
            else:
                failed += 1
                done += 1
                clips_meta.append({"id": cid, "status": "failed", "error": clip.error or "synthesis_failed"})

        pending = max(0, total - done)
        all_done = pending == 0
        if all_done:
            status_label = f"озвучка готова ({ready}/{total})" if ready > 0 else ""
        else:
            current_idx = active_idx if active_idx is not None else min(done + 1, max(1, total))
            status_label = f"озвучивает реплику {current_idx}/{total}..."

        return {
            "total": total,
            "done": done,
            "ready": ready,
            "failed": failed,
            "pending": pending,
            "unknown": unknown,
            "all_done": all_done,
            "status_label": status_label,
            "clips": clips_meta,
        }

    async def get_batch_clip(
        self,
        clip_id: str,
        wait_timeout: float = 120.0,
    ) -> Tuple[Optional[bytes], Optional[str]]:
        """
        Возвращает готовые WAV-байты пакетного клипа.
        Если клип ещё синтезируется в фоне, ждёт его done_event без запуска дубликата на GPU.
        """
        self._prune_batch_clips()
        clip = self._batch_clips.get(clip_id)
        if clip is None:
            return None, "not_found"
        if not clip.done_event.is_set():
            try:
                await asyncio.wait_for(clip.done_event.wait(), timeout=wait_timeout)
            except asyncio.TimeoutError:
                return None, "timeout"
        if clip.audio is not None:
            return clip.audio, None
        return None, clip.error or "synthesis_failed"
