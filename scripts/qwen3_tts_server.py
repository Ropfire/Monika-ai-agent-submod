"""Unified Qwen3-TTS HTTP server for Monika AI Agent (/v1/tts) and SubWave (/v1/audio/speech)."""
from __future__ import annotations

import asyncio
import io
import logging
import os
import re
import subprocess
import sys
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import soundfile as sf
import torch
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", line_buffering=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("qwen3_tts_server")

MODEL_DIR = os.getenv("QWEN3_MODEL_DIR", r"E:\ai_models\tts_bench\models\qwen3-tts-1.7b-base").strip()
VOICES_DIRS_RAW = os.getenv("QWEN3_VOICES_DIRS", r"E:\ai_models\tts_bench\voices").strip()
DEFAULT_VOICE = os.getenv("QWEN3_DEFAULT_VOICE", "monika").strip().lower()
DEFAULT_LANGUAGE = os.getenv("QWEN3_DEFAULT_LANGUAGE", "Russian").strip() or "Russian"
DTYPE_NAME = os.getenv("QWEN3_DTYPE", "bfloat16").strip().lower()
DEVICE = os.getenv("QWEN3_DEVICE", "cuda:0").strip()
HOST = os.getenv("QWEN3_HOST", "0.0.0.0").strip()
PORT = int(os.getenv("QWEN3_PORT", "7865"))
MAX_PROMPT_CACHE = max(2, int(os.getenv("QWEN3_MAX_PROMPT_CACHE", "16")))
FORCE_XVEC = os.getenv("QWEN3_FORCE_XVEC", "0").strip().lower() in ("1", "true", "yes", "on")
XVEC_VOICES = {
    v.strip().lower()
    for v in os.getenv("QWEN3_XVEC_VOICES", "monika,ref_yt_monika_en,azura").split(",")
    if v.strip()
}

_TAG_RE = re.compile(r"\[[^\]]{1,40}\]")
_THINK_RE = re.compile(r"<(?:think|thought)>[\s\S]*?</(?:think|thought)>", flags=re.IGNORECASE)


def _clean_tts_text(text: str) -> str:
    cleaned = _THINK_RE.sub("", text or "")
    cleaned = _TAG_RE.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _parse_voice_dirs() -> List[Path]:
    sep = ";" if os.name == "nt" else ":"
    dirs: List[Path] = []
    for raw in VOICES_DIRS_RAW.split(sep):
        raw = raw.strip()
        if not raw:
            continue
        p = Path(raw)
        if p.exists() and p.is_dir():
            dirs.append(p)
    return dirs


def _scan_voices() -> Dict[str, Path]:
    """Map lowercase voice stem -> wav file path (first directory wins)."""
    voices: Dict[str, Path] = {}
    for d in _parse_voice_dirs():
        for ext in ("*.wav", "*.mp3", "*.flac", "*.ogg"):
            for fp in sorted(d.glob(ext)):
                key = fp.stem.lower()
                if key not in voices:
                    voices[key] = fp
    return voices


def _resolve_dtype() -> torch.dtype:
    if DTYPE_NAME in ("fp16", "float16", "half"):
        return torch.float16
    if DTYPE_NAME in ("fp32", "float32"):
        return torch.float32
    return torch.bfloat16


class TTSState:
    def __init__(self) -> None:
        self.model: Any = None
        self.lock = asyncio.Lock()
        self.prompt_cache: OrderedDict[Tuple[str, bool], Any] = OrderedDict()
        self.load_s: float = 0.0
        self.voices: Dict[str, Path] = {}

    def refresh_voices(self) -> Dict[str, Path]:
        self.voices = _scan_voices()
        return self.voices

    def resolve_voice_file(self, requested: Optional[str]) -> Tuple[str, Path]:
        if not self.voices:
            self.refresh_voices()
        req = (requested or "").strip().lower()
        if req:
            # Strip extension if caller passed filename
            req_stem = Path(req).stem.lower()
            if req_stem in self.voices:
                return req_stem, self.voices[req_stem]
            # Refresh once in case a new voice file was dropped in
            self.refresh_voices()
            if req_stem in self.voices:
                return req_stem, self.voices[req_stem]
            # Partial match (e.g. "monika" matching "ref_yt_monika_en" or "azura" matching "azura_zubkova_ref")
            for k, p in self.voices.items():
                if req_stem in k:
                    return k, p
        # Fallback to default voice
        if DEFAULT_VOICE in self.voices:
            return DEFAULT_VOICE, self.voices[DEFAULT_VOICE]
        if self.voices:
            first_key = next(iter(self.voices))
            return first_key, self.voices[first_key]
        raise HTTPException(status_code=500, detail=f"No voice reference WAVs found in {VOICES_DIRS_RAW}")

    def get_or_build_prompt(self, voice_key: str, wav_path: Path) -> Any:
        txt_path = wav_path.with_suffix(".txt")
        use_xvec = FORCE_XVEC or (voice_key in XVEC_VOICES) or (not txt_path.exists())
        cache_key = (str(wav_path), use_xvec)
        if cache_key in self.prompt_cache:
            self.prompt_cache.move_to_end(cache_key)
            return self.prompt_cache[cache_key]

        ref_text: Optional[str] = None
        if not use_xvec and txt_path.exists():
            raw_txt = txt_path.read_text(encoding="utf-8", errors="ignore").strip()
            if raw_txt:
                ref_text = raw_txt
            else:
                use_xvec = True

        t0 = time.time()
        prompt = self.model.create_voice_clone_prompt(
            ref_audio=str(wav_path),
            ref_text=ref_text,
            x_vector_only_mode=use_xvec,
        )
        logger.info(
            "Built voice_clone_prompt for '%s' (%s, xvec=%s) in %.2fs",
            voice_key,
            wav_path.name,
            use_xvec,
            time.time() - t0,
        )
        self.prompt_cache[cache_key] = prompt
        self.prompt_cache.move_to_end(cache_key)
        while len(self.prompt_cache) > MAX_PROMPT_CACHE:
            self.prompt_cache.popitem(last=False)
        return prompt

    def synthesize_sync(self, text: str, voice_name: Optional[str], language: str) -> Tuple[bytes, int, float, str]:
        voice_key, wav_path = self.resolve_voice_file(voice_name)
        prompt = self.get_or_build_prompt(voice_key, wav_path)

        if torch.cuda.is_available():
            torch.cuda.synchronize()
        t0 = time.time()
        wavs, sr = self.model.generate_voice_clone(
            text=text,
            language=language or DEFAULT_LANGUAGE,
            voice_clone_prompt=prompt,
        )
        if torch.cuda.is_available():
            torch.cuda.synchronize()
        dt = time.time() - t0

        audio = np.asarray(wavs[0], dtype=np.float32)
        dur = len(audio) / float(sr) if sr else 0.0
        buf = io.BytesIO()
        sf.write(buf, audio, sr, format="WAV", subtype="PCM_16")
        logger.info(
            "Synthesized voice='%s' len=%d chars -> audio=%.2fs in %.2fs (RTF=%.2f)",
            voice_key,
            len(text),
            dur,
            dt,
            dt / dur if dur > 0 else 0.0,
        )
        return buf.getvalue(), int(sr), dur, voice_key


state = TTSState()


def _wav_to_mp3(wav_bytes: bytes) -> bytes:
    proc = subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "wav", "-i", "pipe:0", "-f", "mp3", "-b:a", "192k", "pipe:1"],
        input=wav_bytes,
        capture_output=True,
        check=True,
    )
    return proc.stdout


@asynccontextmanager
async def lifespan(_app: FastAPI):
    from qwen_tts import Qwen3TTSModel

    dtype = _resolve_dtype()
    logger.info("Loading Qwen3-TTS from %s (device=%s, dtype=%s)...", MODEL_DIR, DEVICE, dtype)
    t0 = time.time()
    state.model = Qwen3TTSModel.from_pretrained(MODEL_DIR, device_map=DEVICE, dtype=dtype)
    if torch.cuda.is_available():
        torch.cuda.synchronize()
    state.load_s = time.time() - t0
    state.refresh_voices()
    vram = torch.cuda.memory_allocated() / (1024 ** 3) if torch.cuda.is_available() else 0.0
    logger.info(
        "Qwen3-TTS ready in %.2fs | VRAM=%.2f GB | voices=%d (%s)",
        state.load_s,
        vram,
        len(state.voices),
        list(state.voices.keys())[:10],
    )
    # Pre-warm default voice prompt
    if state.voices:
        try:
            vk, vp = state.resolve_voice_file(DEFAULT_VOICE)
            state.get_or_build_prompt(vk, vp)
        except Exception as exc:
            logger.warning("Default voice pre-warm skipped: %s", exc)
    yield


app = FastAPI(title="Qwen3-TTS Unified Server", lifespan=lifespan)


class MonikaTTSRequest(BaseModel):
    text: str
    reference_id: Optional[str] = None
    voice: Optional[str] = None
    emotion: Optional[str] = None
    language: Optional[str] = None
    format: Optional[str] = "wav"


class OpenAISpeechRequest(BaseModel):
    model: Optional[str] = "qwen3-tts"
    input: str
    voice: Optional[str] = None
    response_format: Optional[str] = "wav"
    speed: Optional[float] = 1.0
    language: Optional[str] = None


@app.get("/health")
@app.get("/v1/health")
async def health():
    vram = round(torch.cuda.memory_allocated() / (1024 ** 3), 2) if torch.cuda.is_available() else 0.0
    return {
        "status": "ok" if state.model is not None else "loading",
        "engine": "qwen3-tts",
        "model_dir": Path(MODEL_DIR).name,
        "device": DEVICE,
        "dtype": DTYPE_NAME,
        "load_s": round(state.load_s, 2),
        "vram_gb": vram,
        "default_voice": DEFAULT_VOICE,
        "voices_count": len(state.voices),
        "cached_prompts": len(state.prompt_cache),
    }


@app.get("/v1/voices")
async def list_voices():
    voices = state.refresh_voices()
    return {"default": DEFAULT_VOICE, "voices": sorted(voices.keys())}


@app.post("/v1/tts")
async def monika_tts(req: MonikaTTSRequest):
    clean = _clean_tts_text(req.text)
    if not clean:
        raise HTTPException(status_code=400, detail="Empty text after tag cleanup")
    voice_req = req.reference_id or req.voice or DEFAULT_VOICE
    lang = req.language or DEFAULT_LANGUAGE
    async with state.lock:
        wav_bytes, _sr, _dur, used_voice = await asyncio.to_thread(
            state.synthesize_sync, clean, voice_req, lang
        )
    fmt = (req.format or "wav").lower()
    if fmt == "mp3":
        mp3_bytes = await asyncio.to_thread(_wav_to_mp3, wav_bytes)
        return Response(content=mp3_bytes, media_type="audio/mpeg", headers={"X-TTS-Voice": used_voice})
    return Response(content=wav_bytes, media_type="audio/wav", headers={"X-TTS-Voice": used_voice})


@app.post("/v1/audio/speech")
async def openai_speech(req: OpenAISpeechRequest):
    clean = _clean_tts_text(req.input)
    if not clean:
        raise HTTPException(status_code=400, detail="Empty input after tag cleanup")
    voice_req = req.voice or DEFAULT_VOICE
    lang = req.language or DEFAULT_LANGUAGE
    async with state.lock:
        wav_bytes, _sr, _dur, used_voice = await asyncio.to_thread(
            state.synthesize_sync, clean, voice_req, lang
        )
    fmt = (req.response_format or "wav").lower()
    if fmt == "mp3":
        mp3_bytes = await asyncio.to_thread(_wav_to_mp3, wav_bytes)
        return Response(content=mp3_bytes, media_type="audio/mpeg", headers={"X-TTS-Voice": used_voice})
    return Response(content=wav_bytes, media_type="audio/wav", headers={"X-TTS-Voice": used_voice})


if __name__ == "__main__":
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")
