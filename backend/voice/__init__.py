"""Monika Voice Subsystem (Phase 4): Fish Audio TTS, Silent Mode, and STT."""
from backend.voice.router import (
    SilentModeRequest,
    SynthesizeVoiceRequest,
    TranscribeRequest,
    voice_router,
)
from backend.voice.service import (
    DEFAULT_FISH_AUDIO_URL,
    MAS_EMOTION_TO_FISH_TAG,
    VoiceError,
    VoiceInputError,
    VoiceService,
    VoiceSilentModeError,
    VoiceSynthesisError,
    VoiceUnavailableError,
    extract_mas_expression_code,
    format_fish_audio_text,
    load_sprite_emotion_map,
    resolve_emotion_tag,
    strip_mas_tags,
)

__all__ = [
    "DEFAULT_FISH_AUDIO_URL",
    "MAS_EMOTION_TO_FISH_TAG",
    "SilentModeRequest",
    "SynthesizeVoiceRequest",
    "TranscribeRequest",
    "VoiceError",
    "VoiceInputError",
    "VoiceService",
    "VoiceSilentModeError",
    "VoiceSynthesisError",
    "VoiceUnavailableError",
    "extract_mas_expression_code",
    "format_fish_audio_text",
    "load_sprite_emotion_map",
    "resolve_emotion_tag",
    "strip_mas_tags",
    "voice_router",
]
