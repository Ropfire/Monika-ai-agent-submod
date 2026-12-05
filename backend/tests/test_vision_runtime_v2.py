"""Tests for Vision v2: header probe, budget ladder, fallback model, consent_epoch, quota & routes."""
import asyncio
import base64
from pathlib import Path
import struct

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from backend.perception.vision import (
    VisionAnalyzer,
    VisionDisabledError,
    fit_images_to_turn_budget,
    normalize_image_for_vlm_bytes,
    probe_image_header_bytes,
    vision_router,
)


def _make_minimal_png(width: int = 320, height: int = 180) -> bytes:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    # Valid PNG signature + IHDR chunk (enough for header probe & magic detection)
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + ihdr + b"\x00\x00\x00\x00"


def _make_minimal_jpeg(width: int = 640, height: int = 360) -> bytes:
    sof0 = struct.pack(">BHHB", 8, height, width, 3) + b"\x01\x11\x00\x02\x11\x01\x03\x11\x01"
    return b"\xff\xd8\xff\xc0" + struct.pack(">H", len(sof0) + 2) + sof0 + b"\xff\xd9"


def test_probe_image_header_and_passthrough():
    png = _make_minimal_png(800, 600)
    assert probe_image_header_bytes(png) == ("image/png", 800, 600)

    jpg = _make_minimal_jpeg(1280, 720)
    assert probe_image_header_bytes(jpg) == ("image/jpeg", 1280, 720)

    out_bytes, out_mime = normalize_image_for_vlm_bytes(jpg)
    # JPEG already <= 1280x720 must pass through untouched
    assert out_bytes == jpg
    assert out_mime == "image/jpeg"


def test_fit_images_to_turn_budget_preserves_latest():
    f1 = (_make_minimal_jpeg(100, 100) + b"A" * 5000, "image/jpeg")
    f2 = (_make_minimal_jpeg(100, 100) + b"B" * 5000, "image/jpeg")
    f3 = (_make_minimal_jpeg(100, 100) + b"C" * 5000, "image/jpeg")
    f4 = (_make_minimal_jpeg(100, 100) + b"D" * 5000, "image/jpeg")
    fitted = fit_images_to_turn_budget([f1, f2, f3, f4], max_total_bytes=6000)
    assert len(fitted) == 1
    assert fitted[0][0].endswith(b"D" * 5000)


def test_vision_fallback_model_and_glance_waiter(tmp_path):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        payload = json.loads(request.content.decode("utf-8"))
        model = payload.get("model")
        calls.append(model)
        if model == "nvidia/nemotron-3.5-super-vl:free":
            return httpx.Response(503, json={"error": "upstream overloaded"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "На экране открыт редактор VS Code с тестами."}}]})

    async def _run():
        va = VisionAnalyzer(
            allow_screenshots=True,
            provider="cliproxy",
            base_url="http://localhost:8317/v1",
            api_key="test-key",
            vision_model="nvidia/nemotron-3.5-super-vl:free",
            vision_fallback_model="google/gemma-4-31b-it:free",
            state_file=str(tmp_path / "vision_state.json"),
            http_client_factory=lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        req = va.request_glance(reason="Check tests", target="active_monitor")
        directive = va.consume_directive("work")
        assert directive["requested"] is True
        assert directive["request_id"] == req["request_id"]

        b64 = base64.b64encode(_make_minimal_jpeg()).decode("ascii")
        wait_task = asyncio.create_task(va.wait_for_glance_result(req["request_id"], timeout=5.0))
        await asyncio.sleep(0.02)
        res = await va.analyze_base64(
            f"data:image/jpeg;base64,{b64}",
            hint="VS Code",
            request_id=req["request_id"],
            consent_epoch=req["consent_epoch"],
        )
        awaited = await wait_task
        assert calls == ["nvidia/nemotron-3.5-super-vl:free", "google/gemma-4-31b-it:free"]
        assert res["model"] == "google/gemma-4-31b-it:free"
        assert res["fallback_used"] is True
        assert awaited is not None and awaited["summary"] == res["summary"]

    asyncio.run(_run())


def test_consent_epoch_revocation_aborts_stale_frame(tmp_path):
    va = VisionAnalyzer(
        allow_screenshots=True,
        provider="cliproxy",
        base_url="http://localhost:8317/v1",
        api_key="test-key",
        vision_model="nvidia/nemotron-3.5-super-vl:free",
        state_file=str(tmp_path / "vision_state.json"),
    )
    old_epoch = va.consent_epoch
    va.update_runtime_settings(privacy_mode=True)
    assert va.consent_epoch == old_epoch + 1
    va.update_runtime_settings(privacy_mode=False)

    b64 = base64.b64encode(_make_minimal_jpeg()).decode("ascii")
    with pytest.raises(VisionDisabledError):
        asyncio.run(va.analyze_base64(f"data:image/jpeg;base64,{b64}", consent_epoch=old_epoch))


def test_save_frames_quota_auto_pruning(tmp_path):
    va = VisionAnalyzer(
        allow_screenshots=True,
        save_frames=True,
        storage_dir=str(tmp_path / "frames"),
        storage_max_mb=1,
        state_file=str(tmp_path / "vision_state.json"),
    )
    va.storage_max_bytes = 200  # strict tiny cap for unit test
    va._save_frame_with_quota(b"1" * 120, "image/jpeg")
    va._save_frame_with_quota(b"2" * 120, "image/jpeg")
    files = list((tmp_path / "frames").glob("*.jpg"))
    total_size = sum(f.stat().st_size for f in files)
    assert total_size <= 200
    assert len(files) == 1


def test_vision_toggle_and_request_routes(monkeypatch, tmp_path):
    monkeypatch.setenv("MONIKA_API_TOKEN", "secret-api")
    monkeypatch.setenv("MONIKA_TELEMETRY_TOKEN", "secret-telemetry-token-0123456789abcdef")
    va = VisionAnalyzer(
        allow_screenshots=True,
        provider="cliproxy",
        base_url="http://localhost:8317/v1",
        api_key="test-key",
        vision_model="nvidia/nemotron-3.5-super-vl:free",
        state_file=str(tmp_path / "vision_state.json"),
    )
    app = FastAPI()
    app.include_router(vision_router(lambda: va))
    client = TestClient(app)

    r_unauth = client.post("/api/perception/vision/toggle", json={"privacy_mode": True})
    assert r_unauth.status_code == 401

    r_ok = client.post(
        "/api/perception/vision/toggle",
        headers={"Authorization": "Bearer secret-api"},
        json={"privacy_mode": True, "proactive_cooldown_seconds": 420},
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["privacy_mode"] is True
    assert r_ok.json()["proactive_cooldown_seconds"] == 420

    r_blocked_req = client.post(
        "/api/perception/vision/request",
        headers={"Authorization": "Bearer secret-api"},
        json={"reason": "test", "wait_seconds": 0},
    )
    assert r_blocked_req.status_code == 403

    r_tel = client.post(
        "/api/perception/vision/toggle",
        headers={"Authorization": "Bearer secret-telemetry-token-0123456789abcdef"},
        json={"privacy_mode": False},
    )
    assert r_tel.status_code == 200
    r_req = client.post(
        "/api/perception/vision/request",
        headers={"Authorization": "Bearer secret-api"},
        json={"reason": "check game", "wait_seconds": 0},
    )
    assert r_req.status_code == 200
    assert r_req.json()["requested"] is True


def test_vlm_rotation_and_deepseek_third_fallback(tmp_path):
    import json
    tried: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        model = body.get("model")
        tried.append(model)
        if len(tried) >= 3 and model in (
            "nvidia/nemotron-3.5-super-vl:free",
            "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
        ):
            return httpx.Response(429, json={"error": "rate limited"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "Открыт редактор кода."}}]})

    async def _run():
        va = VisionAnalyzer(
            allow_screenshots=True,
            provider="cliproxy",
            base_url="http://localhost:8317/v1",
            api_key="test-key",
            vision_model="nvidia/nemotron-3.5-super-vl:free",
            vision_fallback_model="nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
            primary_model="deepseek-v4.1-flash-1017-kinetic",
            rotate_models=True,
            state_file=str(tmp_path / "vision_state.json"),
            http_client_factory=lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        assert va._candidate_models(rotation_idx=0) == [
            "nvidia/nemotron-3.5-super-vl:free",
            "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
            "deepseek-v4.1-flash-1017-kinetic",
        ]
        assert va._candidate_models(rotation_idx=1) == [
            "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
            "nvidia/nemotron-3.5-super-vl:free",
            "deepseek-v4.1-flash-1017-kinetic",
        ]
        payload = va._build_multimodal_payload(_make_minimal_jpeg(), "image/jpeg")
        assert payload["max_tokens"] >= 600
        assert payload.get("reasoning") == {"effort": "low"}

        b64 = base64.b64encode(_make_minimal_jpeg()).decode("ascii")
        r1 = await va.analyze_base64(f"data:image/jpeg;base64,{b64}")
        r2 = await va.analyze_base64(f"data:image/jpeg;base64,{b64}")
        r3 = await va.analyze_base64(f"data:image/jpeg;base64,{b64}")

        assert r1["model"] == "nvidia/nemotron-3.5-super-vl:free"
        assert r2["model"] == "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free"
        assert r3["model"] == "deepseek-v4.1-flash-1017-kinetic"

    asyncio.run(_run())


def test_default_config_uses_single_primary_41_without_rotation():
    from backend.config import AppConfig

    cfg = AppConfig()
    va = VisionAnalyzer.from_config(cfg)
    assert va.rotate_models is False
    assert va.vision_model == "deepseek-v4.1-flash-1017-kinetic"
    assert va.vision_fallback_model == ""
    assert va._candidate_models() == ["deepseek-v4.1-flash-1017-kinetic"]
