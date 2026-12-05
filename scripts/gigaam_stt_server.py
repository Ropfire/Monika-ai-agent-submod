"""Lightweight CPU STT server using sherpa-onnx (GigaAM-v2) with OpenAI-compatible API."""
from __future__ import annotations

import argparse
import array
import asyncio
import io
import logging
import os
from pathlib import Path
import shutil
import struct
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Sequence
import wave

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", line_buffering=True)

try:
    import numpy as np  # type: ignore[import-not-found]
except ImportError:
    np = None  # type: ignore[assignment]
from fastapi import FastAPI, HTTPException, Request

logger = logging.getLogger("monika.gigaam_stt")


def decode_wav_fast_16k_mono(audio_bytes: bytes) -> Optional[Any]:
    """Fast pure-Python decode when payload is already 16kHz mono PCM16 WAV."""
    if len(audio_bytes) < 44 or audio_bytes[:4] != b"RIFF":
        return None
    try:
        with wave.open(io.BytesIO(audio_bytes), "rb") as wf:
            channels = wf.getnchannels()
            rate = wf.getframerate()
            width = wf.getsampwidth()
            if channels != 1 or rate != 16000 or width != 2:
                return None
            frames = wf.readframes(wf.getnframes())
        if not frames:
            return [] if np is None else np.zeros(0, dtype=np.float32)
        if np is not None:
            return (np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0).tolist()
        pcm = array.array("h")
        pcm.frombytes(frames)
        return [s / 32768.0 for s in pcm]
    except Exception:
        return None


async def decode_audio_to_16k_float32(audio_bytes: bytes) -> List[float]:
    """Decode WAV/OGG/WebM/MP3 bytes into 16kHz mono float32 samples using fast WAV path or ffmpeg."""
    fast = decode_wav_fast_16k_mono(audio_bytes)
    if fast is not None:
        return fast

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        if len(audio_bytes) >= 44 and audio_bytes[:4] == b"RIFF":
            with wave.open(io.BytesIO(audio_bytes), "rb") as wf:
                channels = max(1, wf.getnchannels())
                rate = max(8000, wf.getframerate())
                width = wf.getsampwidth()
                frames = wf.readframes(wf.getnframes())
            if width == 2 and frames:
                pcm = array.array("h")
                pcm.frombytes(frames)
                floats = [s / 32768.0 for s in pcm]
                if channels > 1:
                    floats = [
                        sum(floats[i : i + channels]) / channels
                        for i in range(0, len(floats) - (len(floats) % channels), channels)
                    ]
                if rate != 16000 and len(floats) > 1 and np is not None:
                    new_len = max(1, int(round(len(floats) * (16000.0 / rate))))
                    xp = np.linspace(0.0, 1.0, len(floats))
                    x = np.linspace(0.0, 1.0, new_len)
                    return np.interp(x, xp, np.array(floats, dtype=np.float32)).astype(np.float32).tolist()
                return floats
        raise RuntimeError("ffmpeg not found in PATH for non-16kHz WAV audio decoding")

    proc = await asyncio.create_subprocess_exec(
        ffmpeg_bin,
        "-y",
        "-loglevel",
        "error",
        "-i",
        "pipe:0",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-f",
        "f32le",
        "pipe:1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await asyncio.wait_for(proc.communicate(input=audio_bytes), timeout=25.0)
    if proc.returncode != 0:
        err_txt = stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg decode failed ({proc.returncode}): {err_txt}")
    if not stdout:
        return []
    if np is not None:
        return np.frombuffer(stdout, dtype=np.float32).tolist()
    count = len(stdout) // 4
    return list(struct.unpack(f"<{count}f", stdout[: count * 4]))


def _find_first_existing(base_dir: Path, candidates: Sequence[str]) -> Optional[Path]:
    for name in candidates:
        p = base_dir / name
        if p.is_file():
            return p
    for pattern in candidates:
        if "*" in pattern:
            matches = sorted(base_dir.glob(pattern))
            if matches:
                return matches[0]
    return None


def load_sherpa_gigaam_recognizer(model_dir: Path, num_threads: int = 4) -> Any:
    """Load sherpa-onnx OfflineRecognizer from a GigaAM-v2 CTC or Transducer directory."""
    import sherpa_onnx  # type: ignore[import-not-found]

    tokens = _find_first_existing(model_dir, ("tokens.txt", "*.tokens.txt"))
    if tokens is None:
        raise FileNotFoundError(f"tokens.txt not found in {model_dir}")

    encoder = _find_first_existing(model_dir, ("encoder.int8.onnx", "encoder.onnx", "encoder*.onnx"))
    decoder = _find_first_existing(model_dir, ("decoder.int8.onnx", "decoder.onnx", "decoder*.onnx"))
    joiner = _find_first_existing(model_dir, ("joiner.int8.onnx", "joiner.onnx", "joiner*.onnx"))

    if encoder and decoder and joiner:
        print(f"[ЭТАП 1/2: Загрузка модели sherpa-onnx GigaAM-v2] Transducer: {encoder.name}", flush=True)
        return sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=str(encoder),
            decoder=str(decoder),
            joiner=str(joiner),
            tokens=str(tokens),
            num_threads=num_threads,
            sample_rate=16000,
            feature_dim=64,
            decoding_method="greedy_search",
            provider="cpu",
        )

    ctc_model = _find_first_existing(model_dir, ("model.int8.onnx", "model.onnx", "*.onnx"))
    if ctc_model is None:
        raise FileNotFoundError(f"No .onnx model found in {model_dir}")

    print(f"[ЭТАП 1/2: Загрузка модели sherpa-onnx GigaAM-v2] NeMo CTC: {ctc_model.name}", flush=True)
    return sherpa_onnx.OfflineRecognizer.from_nemo_ctc(
        model=str(ctc_model),
        tokens=str(tokens),
        num_threads=num_threads,
        sample_rate=16000,
        feature_dim=64,
        decoding_method="greedy_search",
        provider="cpu",
    )


def _extract_multipart_audio_simple(content_type: str, body: bytes) -> Optional[bytes]:
    """Parse multipart/form-data `file` field without requiring python-multipart."""
    if "boundary=" not in content_type:
        return None
    raw_boundary = content_type.split("boundary=", 1)[1].split(";", 1)[0].strip().strip('"')
    if not raw_boundary:
        return None
    sep = ("--" + raw_boundary).encode("latin-1")
    for part in body.split(sep):
        if b"\r\n\r\n" not in part:
            continue
        header_blob, payload = part.split(b"\r\n\r\n", 1)
        header_text = header_blob.decode("utf-8", errors="replace")
        if 'name="file"' in header_text:
            if payload.endswith(b"\r\n"):
                payload = payload[:-2]
            return payload
    return None


def create_gigaam_app(
    *,
    model_dir: Optional[Path] = None,
    recognizer: Any = None,
    recognizer_factory: Optional[Callable[[], Any]] = None,
    model_name: str = "gigaam-v2",
    api_key: Optional[str] = None,
    num_threads: int = 4,
) -> FastAPI:
    """Build FastAPI app exposing `/v1/health` and OpenAI-compatible `/v1/audio/transcriptions`."""
    app = FastAPI(title="Monika GigaAM-v2 CPU STT Server")
    state: Dict[str, Any] = {
        "recognizer": recognizer,
        "load_error": None,
        "requests_ok": 0,
    }
    expected_key = (api_key if api_key is not None else os.getenv("GIGAAM_STT_API_KEY", "")).strip()

    def _get_recognizer() -> Any:
        if state["recognizer"] is not None:
            return state["recognizer"]
        if recognizer_factory is not None:
            state["recognizer"] = recognizer_factory()
            return state["recognizer"]
        if model_dir is not None:
            state["recognizer"] = load_sherpa_gigaam_recognizer(model_dir, num_threads=num_threads)
            return state["recognizer"]
        raise RuntimeError("No GigaAM recognizer or model_dir configured")

    def _run_recognize(samples: Sequence[float]) -> str:
        rec = _get_recognizer()
        stream = rec.create_stream()
        stream.accept_waveform(16000, list(samples))
        rec.decode_stream(stream)
        res = getattr(stream, "result", None)
        return str(getattr(res, "text", res or "") or "").strip()

    @app.get("/v1/health")
    @app.get("/health")
    async def health() -> Dict[str, Any]:
        loaded = state["recognizer"] is not None
        ready = loaded or recognizer_factory is not None or (model_dir is not None and model_dir.exists())
        return {
            "status": "ok" if ready else "degraded",
            "model": model_name,
            "loaded": loaded,
            "model_dir": str(model_dir) if model_dir else None,
            "requests_ok": state["requests_ok"],
            "error": state["load_error"],
        }

    @app.post("/v1/audio/transcriptions")
    async def transcribe_endpoint(request: Request) -> Dict[str, Any]:
        if expected_key:
            auth = request.headers.get("authorization", "")
            if auth != f"Bearer {expected_key}":
                raise HTTPException(status_code=401, detail="Invalid STT API key")

        raw_body = await request.body()
        ctype = (request.headers.get("content-type") or "").lower()
        audio_bytes = raw_body
        if "multipart/form-data" in ctype:
            extracted = _extract_multipart_audio_simple(request.headers.get("content-type", ""), raw_body)
            if extracted is None:
                raise HTTPException(status_code=400, detail="Missing 'file' field in multipart payload")
            audio_bytes = extracted

        if not audio_bytes:
            raise HTTPException(status_code=400, detail="Empty audio payload")

        t0 = time.perf_counter()
        try:
            samples = await decode_audio_to_16k_float32(audio_bytes)
            if len(samples) == 0:
                return {"text": "", "language": "ru", "model": model_name, "latency_ms": 0.0}
            text = await asyncio.to_thread(_run_recognize, samples)
            state["requests_ok"] += 1
            state["load_error"] = None
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            dur_sec = round(len(samples) / 16000.0, 2)
            print(
                f"[GigaAM STT] dur={dur_sec}s | latency={latency_ms}ms | text={text[:80]!r}",
                flush=True,
            )
            return {
                "text": text,
                "language": "ru",
                "model": model_name,
                "duration_sec": dur_sec,
                "latency_ms": latency_ms,
            }
        except HTTPException:
            raise
        except Exception as exc:
            state["load_error"] = str(exc)
            raise HTTPException(status_code=503, detail=f"STT inference failed: {exc}") from exc

    return app


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Monika GigaAM-v2 CPU STT Server")
    parser.add_argument("--host", default="0.0.0.0", help="Listen host")
    parser.add_argument("--port", type=int, default=7870, help="Listen port (default 7870)")
    parser.add_argument(
        "--model-dir",
        default=os.getenv("GIGAAM_MODEL_DIR", "./models/gigaam-v2"),
        help="Path to sherpa-onnx GigaAM-v2 directory (onnx + tokens.txt)",
    )
    parser.add_argument("--threads", type=int, default=int(os.getenv("GIGAAM_THREADS", "4")), help="CPU threads")
    parser.add_argument("--preload", action="store_true", help="Load ONNX model immediately at startup")
    args = parser.parse_args(argv)

    import uvicorn  # type: ignore[import-not-found]

    model_path = Path(args.model_dir).expanduser()
    recognizer = None
    if args.preload:
        recognizer = load_sherpa_gigaam_recognizer(model_path, num_threads=max(1, args.threads))

    app = create_gigaam_app(
        model_dir=model_path,
        recognizer=recognizer,
        num_threads=max(1, args.threads),
    )
    print(f"[ЭТАП 2/2: Запуск HTTP-сервера STT] http://{args.host}:{args.port}/v1/audio/transcriptions", flush=True)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
