"""OpenAI-compatible GPU STT server (faster-whisper on RTX 3060) for Monika AI Tier 2."""
from __future__ import annotations

import argparse
import io
import os
import sys
import tempfile
import time
from typing import Optional

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", line_buffering=True)

from fastapi import FastAPI, HTTPException, Request
import uvicorn


def _register_cuda_dll_dirs() -> None:
    if os.name != "nt":
        return
    import sysconfig
    sp = sysconfig.get_path("purelib") or ""
    for sub in (os.path.join(sp, "torch", "lib"), os.path.join(sp, "ctranslate2")):
        if os.path.isdir(sub):
            os.environ["PATH"] = sub + os.pathsep + os.environ.get("PATH", "")
            if hasattr(os, "add_dll_directory"):
                try:
                    os.add_dll_directory(sub)
                except OSError:
                    pass


_register_cuda_dll_dirs()
from faster_whisper import WhisperModel

DEFAULT_PROMPT = (
    "Моника, Моня, привет. Расскажи, пожалуйста, поищи в интернете, "
    "какие новости, погода, напоминание, умный дом."
)


def create_app(
    *,
    model_name: str,
    device: str,
    compute_type: str,
    default_prompt: str,
) -> FastAPI:
    app = FastAPI(title="Monika PC Whisper STT", version="1.0.0")
    print(
        f"[ЭТАП 1/2: Инициализация модели faster-whisper] model={model_name} device={device} compute={compute_type}",
        flush=True,
    )
    t0 = time.perf_counter()
    is_local = os.path.isdir(model_name)
    model = WhisperModel(
        model_name,
        device=device,
        compute_type=compute_type,
        local_files_only=is_local,
    )
    print(
        f"[ЭТАП 2/2: Модель загружена и готова к приёму] load_ms={(time.perf_counter() - t0) * 1000.0:.1f}ms",
        flush=True,
    )

    @app.get("/v1/health")
    async def health():
        return {
            "status": "ok",
            "engine": "faster-whisper",
            "model": model_name,
            "device": device,
            "compute_type": compute_type,
        }

    @app.post("/v1/audio/transcriptions")
    async def transcribe(request: Request):
        t_start = time.perf_counter()
        audio_bytes = b""
        suffix = ".wav"
        language = "ru"
        prompt = default_prompt

        ctype = (request.headers.get("content-type") or "").lower()
        if "multipart/form-data" in ctype:
            form = await request.form()
            upload = form.get("file")
            if upload is None:
                raise HTTPException(status_code=400, detail="Missing 'file' field")
            audio_bytes = await upload.read()
            fname = getattr(upload, "filename", None) or "audio.wav"
            ext = os.path.splitext(fname)[1].lower()
            if ext:
                suffix = ext
            lang_val = str(form.get("language") or "ru").strip()
            if lang_val:
                language = lang_val
            p_val = str(form.get("prompt") or "").strip()
            if p_val:
                prompt = p_val
        else:
            audio_bytes = await request.body()

        if len(audio_bytes) < 64:
            raise HTTPException(status_code=400, detail="Empty audio payload")

        tmp_path: Optional[str] = None
        try:
            with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tf:
                tf.write(audio_bytes)
                tmp_path = tf.name

            segments, info = model.transcribe(
                tmp_path,
                language=language[:2] if language else "ru",
                beam_size=5,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 400},
                initial_prompt=prompt,
                condition_on_previous_text=False,
                temperature=0.0,
            )
            parts = [seg.text.strip() for seg in segments if seg.text and seg.text.strip()]
            text = " ".join(parts).strip()
            dur = float(getattr(info, "duration", 0.0) or 0.0)
            lat_ms = (time.perf_counter() - t_start) * 1000.0
            print(
                f"[Whisper STT] dur={dur:.2f}s | latency={lat_ms:.1f}ms | bytes={len(audio_bytes)} | text={text!r}",
                flush=True,
            )
            return {
                "text": text,
                "language": getattr(info, "language", language) or language,
                "duration": round(dur, 2),
                "model": model_name,
            }
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Monika PC GPU Whisper STT Server")
    parser.add_argument("--host", default=os.getenv("MONIKA_PC_STT_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.getenv("MONIKA_PC_STT_PORT", "7870")))
    default_model = (
        r"E:\ai_models\whisper-large-v3-turbo"
        if os.path.isdir(r"E:\ai_models\whisper-large-v3-turbo")
        else "Systran/faster-whisper-medium"
    )
    parser.add_argument("--model", default=os.getenv("MONIKA_WHISPER_MODEL", default_model))
    parser.add_argument("--device", default=os.getenv("MONIKA_WHISPER_DEVICE", "cuda"))
    parser.add_argument("--compute-type", default=os.getenv("MONIKA_WHISPER_COMPUTE", "float16"))
    parser.add_argument("--prompt", default=os.getenv("MONIKA_WHISPER_PROMPT", DEFAULT_PROMPT))
    args = parser.parse_args()

    app = create_app(
        model_name=args.model,
        device=args.device,
        compute_type=args.compute_type,
        default_prompt=args.prompt,
    )
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
