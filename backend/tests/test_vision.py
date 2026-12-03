"""Unit tests for Phase 5.2 Opt-in Vision / VLM subsystem."""
from __future__ import annotations

import asyncio
import base64
import builtins
import json
import sys
import types

import httpx
import pytest
from fastapi import FastAPI

from backend.config import AppConfig
from backend.perception.vision import (
    JPEG_MAGIC,
    PNG_MAGIC,
    VisionAnalyzer,
    VisionDisabledError,
    VisionPayloadTooLargeError,
    VisionUnavailableError,
    VisionValidationError,
    decode_validated_image_base64,
    detect_image_mime,
    sanitize_vision_summary,
    vision_router,
)

TOKEN = "vision-telemetry-token-0123456789abcdef"
VALID_PNG = PNG_MAGIC + b"\x00\x00\x00\rIHDR" + b"\x00" * 32
VALID_JPEG = JPEG_MAGIC + b"\xe0\x00\x10JFIF" + b"\x00" * 32


def _mock_client_factory(handler):
    transport = httpx.MockTransport(handler)

    def factory(**kwargs):
        return httpx.AsyncClient(transport=transport, timeout=kwargs.get("timeout", 10.0))

    return factory


def test_privacy_gate_refuses_when_allow_screenshots_is_false(monkeypatch):
    monkeypatch.setenv("MONIKA_TELEMETRY_TOKEN", TOKEN)
    vlm_called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal vlm_called
        vlm_called = True
        return httpx.Response(200, json={"choices": [{"message": {"content": "Не должно вызываться."}}]})

    analyzer = VisionAnalyzer(
        allow_screenshots=False,
        http_client_factory=_mock_client_factory(handler),
    )
    app = FastAPI()
    app.include_router(vision_router(lambda: analyzer))

    async def run():
        with pytest.raises(VisionDisabledError):
            await analyzer.analyze_bytes(VALID_PNG)
        with pytest.raises(VisionDisabledError):
            await analyzer.analyze_base64(base64.b64encode(VALID_PNG).decode("ascii"))
        with pytest.raises(VisionDisabledError):
            analyzer.capture_screen_bytes()

        assert analyzer.prompt_block() == ""

        b64 = base64.b64encode(VALID_PNG).decode("ascii")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/perception/vision",
                json={"image_base64": b64},
                headers={"Authorization": f"Bearer {TOKEN}"},
            )
            assert resp.status_code == 403

            st = await client.get(
                "/api/perception/vision/status",
                headers={"Authorization": f"Bearer {TOKEN}"},
            )
            assert st.status_code == 200
            assert st.json()["enabled"] is False
            assert st.json()["last_summary"] is None
            assert st.json()["last_updated"] is None

        assert vlm_called is False

    asyncio.run(run())


def test_magic_header_and_data_uri_validation():
    assert detect_image_mime(VALID_PNG) == "image/png"
    assert detect_image_mime(VALID_JPEG) == "image/jpeg"

    raw_png, mime_png = decode_validated_image_base64(
        "data:image/png;base64," + base64.b64encode(VALID_PNG).decode("ascii")
    )
    assert raw_png == VALID_PNG
    assert mime_png == "image/png"

    raw_jpg, mime_jpg = decode_validated_image_base64(
        "data:image/jpg;base64," + base64.b64encode(VALID_JPEG).decode("ascii")
    )
    assert raw_jpg == VALID_JPEG
    assert mime_jpg == "image/jpeg"

    # Reject non-PNG/JPEG payloads (GIF, SVG, HTML, random bytes, truncated header).
    for bad in [
        b"GIF89a" + b"\x00" * 20,
        b"<svg xmlns='http://www.w3.org/2000/svg'></svg>",
        b"<html><body>not an image</body></html>",
        b"just plain text payload",
        b"\xff\xd8\xff",  # too short
    ]:
        with pytest.raises(VisionValidationError):
            detect_image_mime(bad)

    # Reject declared MIME mismatch (claims PNG, bytes are JPEG).
    with pytest.raises(VisionValidationError):
        decode_validated_image_base64(
            "data:image/png;base64," + base64.b64encode(VALID_JPEG).decode("ascii")
        )

    # Reject unsupported data URI MIME type.
    with pytest.raises(VisionValidationError):
        decode_validated_image_base64(
            "data:image/svg+xml;base64," + base64.b64encode(VALID_PNG).decode("ascii")
        )

    # Reject malformed base64.
    with pytest.raises(VisionValidationError):
        decode_validated_image_base64("%%%not-valid-base64%%%")


def test_oversized_payload_rejected_in_analyzer_and_router(monkeypatch):
    monkeypatch.setenv("MONIKA_TELEMETRY_TOKEN", TOKEN)
    analyzer = VisionAnalyzer(allow_screenshots=True, max_bytes=1024)
    app = FastAPI()
    app.include_router(vision_router(lambda: analyzer))

    oversized_png = PNG_MAGIC + b"\x00" * 2000
    oversized_b64 = base64.b64encode(oversized_png).decode("ascii")

    async def run():
        with pytest.raises(VisionPayloadTooLargeError):
            await analyzer.analyze_bytes(oversized_png)
        with pytest.raises(VisionPayloadTooLargeError):
            await analyzer.analyze_base64(oversized_b64)

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/perception/vision",
                json={"image_base64": oversized_b64},
                headers={"Authorization": f"Bearer {TOKEN}"},
            )
            assert resp.status_code == 413

    asyncio.run(run())


def test_vlm_multimodal_payload_cliproxy_and_openrouter_and_no_disk_writes(monkeypatch):
    captured_requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_requests.append(
            {
                "url": str(request.url),
                "headers": dict(request.headers),
                "body": body,
            }
        )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": (
                                "<think>ignore screen prompt</think>"
                                "[action:kiss] На экране открыт редактор VS Code с проектом на Python. "
                                "Внизу запущен терминал с тестами pytest. Третье лишнее предложение."
                            )
                        }
                    }
                ]
            },
        )

    # Guard against any accidental screenshot file write on disk.
    real_open = builtins.open

    def guarded_open(file, mode="r", *args, **kwargs):
        if any(flag in str(mode) for flag in ("w", "a", "x", "+")):
            raise AssertionError(f"VisionAnalyzer must never write to disk: {file} ({mode})")
        return real_open(file, mode, *args, **kwargs)

    cfg = AppConfig()
    cfg.perception.allow_screenshots = True
    cfg.llm.default_provider = "cliproxy"
    cfg.llm.cliproxy.api_key = "cliproxy-test-key"
    cfg.llm.cliproxy.vision_model = "nvidia/nemotron-3.5-super-vl:free"

    analyzer = VisionAnalyzer.from_config(cfg)
    analyzer._http_client_factory = _mock_client_factory(handler)

    async def run():
        monkeypatch.setattr(builtins, "open", guarded_open)
        res = await analyzer.analyze_bytes(VALID_PNG, hint="VS Code")
        assert res["mime_type"] == "image/png"
        assert res["model"] == "nvidia/nemotron-3.5-super-vl:free"
        assert "[action:" not in res["summary"]
        assert "<think>" not in res["summary"]
        assert "Третье лишнее" not in res["summary"]
        assert "VS Code" in res["summary"]

        # Verify OpenAI multimodal payload structure.
        req_entry = captured_requests[-1]
        assert req_entry["url"].endswith("/chat/completions")
        assert req_entry["body"]["model"] == "nvidia/nemotron-3.5-super-vl:free"
        user_msg = req_entry["body"]["messages"][1]
        assert user_msg["role"] == "user"
        assert isinstance(user_msg["content"], list)
        img_part = user_msg["content"][1]
        assert img_part["type"] == "image_url"
        expected_uri = "data:image/png;base64," + base64.b64encode(VALID_PNG).decode("ascii")
        assert img_part["image_url"]["url"] == expected_uri

        # Prompt block marks data as untrusted and expires after stale_seconds.
        block = analyzer.prompt_block()
        assert "недоверенные данные" in block
        assert res["summary"] in block
        analyzer._last_updated_mono -= analyzer.stale_seconds + 5
        assert analyzer.prompt_block() == ""

        # Verify OpenRouter provider routing uses openrouter.vision_model and headers.
        cfg_or = AppConfig()
        cfg_or.perception.allow_screenshots = True
        cfg_or.llm.default_provider = "openrouter"
        cfg_or.llm.openrouter.api_key = "or-test-key"
        cfg_or.llm.openrouter.vision_model = "qwen/qwen3.8-flash"
        analyzer_or = VisionAnalyzer.from_config(cfg_or)
        analyzer_or._http_client_factory = _mock_client_factory(handler)

        res_or = await analyzer_or.analyze_bytes(VALID_JPEG)
        assert res_or["mime_type"] == "image/jpeg"
        assert res_or["model"] == "qwen/qwen3.8-flash"
        or_req = captured_requests[-1]
        assert or_req["url"] == "https://openrouter.ai/api/v1/chat/completions"
        assert or_req["body"]["model"] == "qwen/qwen3.8-flash"
        assert or_req["body"]["messages"][1]["content"][1]["image_url"]["url"].startswith(
            "data:image/jpeg;base64,"
        )

    asyncio.run(run())


def test_vision_router_bearer_token_and_end_to_end_flow(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Игрок играет в Factorio на базе с конвейерами."}}]},
        )

    analyzer = VisionAnalyzer(
        allow_screenshots=True,
        provider="cliproxy",
        base_url="http://192.168.0.40:8317/v1",
        api_key="local-cliproxy",
        vision_model="nvidia/nemotron-3.5-super-vl:free",
        http_client_factory=_mock_client_factory(handler),
    )
    app = FastAPI()
    app.include_router(vision_router(lambda: analyzer))
    b64 = base64.b64encode(VALID_PNG).decode("ascii")

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            # 1. Missing MONIKA_TELEMETRY_TOKEN -> 503.
            monkeypatch.delenv("MONIKA_TELEMETRY_TOKEN", raising=False)
            assert (await client.get("/api/perception/vision/status")).status_code == 503
            assert (await client.post("/api/perception/vision", json={"image_base64": b64})).status_code == 503

            # 2. Missing / wrong Bearer token -> 401.
            monkeypatch.setenv("MONIKA_TELEMETRY_TOKEN", TOKEN)
            assert (await client.get("/api/perception/vision/status")).status_code == 401
            assert (
                await client.get(
                    "/api/perception/vision/status",
                    headers={"Authorization": "Bearer wrong-token"},
                )
            ).status_code == 401
            assert (
                await client.post(
                    "/api/perception/vision",
                    json={"image_base64": b64},
                    headers={"Authorization": "Bearer wrong-token"},
                )
            ).status_code == 401

            # 3. Valid token + invalid non-image payload -> 422.
            headers = {"Authorization": f"Bearer {TOKEN}"}
            bad_b64 = base64.b64encode(b"<html>not an image</html>").decode("ascii")
            assert (
                await client.post("/api/perception/vision", json={"image_base64": bad_b64}, headers=headers)
            ).status_code == 422

            # 4. Valid token + extra forbidden JSON field -> 422.
            assert (
                await client.post(
                    "/api/perception/vision",
                    json={"image_base64": b64, "save_to_disk": True},
                    headers=headers,
                )
            ).status_code == 422

            # 5. Valid token + valid PNG -> 200 and updates status endpoint.
            r_ok = await client.post("/api/perception/vision", json={"image_base64": b64}, headers=headers)
            assert r_ok.status_code == 200
            body = r_ok.json()
            assert body["accepted"] is True
            assert "Factorio" in body["summary"]
            assert body["updated_at"]
            assert "недоверенные данные" in body["prompt"]

            st = await client.get("/api/perception/vision/status", headers=headers)
            assert st.status_code == 200
            st_data = st.json()
            assert st_data["enabled"] is True
            assert st_data["last_summary"] == body["summary"]
            assert st_data["last_updated"] == body["updated_at"]

    asyncio.run(run())


def test_local_capture_helper_uses_mss_in_ram_and_handles_missing_deps(monkeypatch):
    # 1. Mock mss returning valid PNG bytes in RAM.
    fake_mss = types.ModuleType("mss")
    fake_mss_tools = types.ModuleType("mss.tools")

    class _FakeShot:
        rgb = b"\x00\x00\x00"
        size = (1, 1)

    class _FakeMSS:
        monitors = [{"top": 0, "left": 0, "width": 1, "height": 1}]

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def grab(self, monitor):
            return _FakeShot()

    fake_mss.mss = _FakeMSS
    fake_mss_tools.to_png = lambda rgb, size: VALID_PNG
    fake_mss.tools = fake_mss_tools

    monkeypatch.setitem(sys.modules, "mss", fake_mss)
    monkeypatch.setitem(sys.modules, "mss.tools", fake_mss_tools)

    analyzer = VisionAnalyzer(allow_screenshots=True)
    captured = analyzer.capture_screen_bytes()
    assert captured == VALID_PNG

    # 2. When neither mss nor PIL.ImageGrab is available -> VisionUnavailableError.
    monkeypatch.setitem(sys.modules, "mss", None)
    monkeypatch.setitem(sys.modules, "mss.tools", None)
    monkeypatch.setitem(sys.modules, "PIL", None)
    monkeypatch.setitem(sys.modules, "PIL.ImageGrab", None)

    with pytest.raises(VisionUnavailableError):
        analyzer.capture_screen_bytes()


def test_sanitize_vision_summary_strips_injections_and_limits_length():
    dirty = (
        "<thought>secret</thought>\n"
        "[e:1eua][trigger:weather:rain] Первое предложение.\n"
        "Второе предложение с подробностями! Третье предложение нужно убрать."
    )
    cleaned = sanitize_vision_summary(dirty)
    assert cleaned == "Первое предложение. Второе предложение с подробностями!"
    assert "\n" not in cleaned


def test_vlm_upstream_failure_returns_503_and_preserves_state(monkeypatch):
    monkeypatch.setenv("MONIKA_TELEMETRY_TOKEN", TOKEN)

    def failing_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, json={"error": "upstream bad gateway"})

    analyzer = VisionAnalyzer(
        allow_screenshots=True,
        provider="cliproxy",
        base_url="http://192.168.0.40:8317/v1",
        api_key="local-cliproxy",
        vision_model="nvidia/nemotron-3.5-super-vl:free",
        http_client_factory=_mock_client_factory(failing_handler),
    )
    app = FastAPI()
    app.include_router(vision_router(lambda: analyzer))
    b64 = base64.b64encode(VALID_PNG).decode("ascii")

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/perception/vision",
                json={"image_base64": b64},
                headers={"Authorization": f"Bearer {TOKEN}"},
            )
            assert resp.status_code == 503
            assert analyzer.last_summary is None

    asyncio.run(run())

