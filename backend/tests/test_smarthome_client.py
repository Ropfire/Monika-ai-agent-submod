"""Tests for HomeAssistantService (REST, WS, Camera Vision, CapabilityGateway, Routes, HA component)."""
import ast
import asyncio
import json
from pathlib import Path
import struct

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx

from backend.agent.tools_registry import ToolRegistry
from backend.perception.vision import VisionAnalyzer
from backend.security.guard import SecurityGuard
from backend.smarthome.client import HomeAssistantService
from backend.smarthome.delivery import AsyncOutbox, CapabilityGateway
from backend.smarthome.routes import smarthome_router


def _minimal_jpeg() -> bytes:
    sof0 = struct.pack(">BHHB", 8, 64, 64, 3) + b"\x01\x11\x00\x02\x11\x01\x03\x11\x01"
    return b"\xff\xd8\xff\xc0" + struct.pack(">H", len(sof0) + 2) + sof0 + b"\xff\xd9"


def test_rest_sync_service_idempotency_ws_and_camera_vision(tmp_path):
    calls = []

    def ha_handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.url.path == "/api/monika_bridge/policy":
            return httpx.Response(200, json={
                "mode": "allow_all",
                "denied_entities": ["switch.secret"],
                "readonly_entities": [],
                "allowed_entities": [],
                "allowed_cameras": ["camera.room"],
            })
        if request.url.path == "/api/states":
            return httpx.Response(200, json=[
                {"entity_id": "person.egor", "state": "home", "attributes": {"friendly_name": "Егор"}},
                {"entity_id": "light.desk", "state": "on", "attributes": {"friendly_name": "Лампа на столе"}},
                {"entity_id": "sensor.living_temp", "state": "22.34", "attributes": {"friendly_name": "Комната", "device_class": "temperature"}},
                {"entity_id": "sensor.desk_power", "state": "142.8", "attributes": {"friendly_name": "Мощность", "device_class": "power"}},
                {"entity_id": "switch.secret", "state": "on", "attributes": {"friendly_name": "Секрет"}},
                {"entity_id": "camera.room", "state": "idle", "attributes": {"friendly_name": "Камера"}},
            ])
        if request.url.path == "/api/services/homeassistant/turn_on":
            return httpx.Response(200, json=[])
        if request.url.path == "/api/camera_proxy/camera.room":
            return httpx.Response(200, content=_minimal_jpeg())
        return httpx.Response(404)

    def vlm_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "В комнате светло и никого нет у стола."}}]})

    async def _run():
        va = VisionAnalyzer(
            allow_screenshots=True,
            provider="cliproxy",
            base_url="http://localhost:8317/v1",
            api_key="test-key",
            vision_model="nvidia/nemotron-3.5-super-vl:free",
            state_file=str(tmp_path / "vision.json"),
            http_client_factory=lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(vlm_handler)),
        )
        sh = HomeAssistantService(
            enabled=True,
            ha_url="http://192.168.0.40:8123",
            ha_token="test-ha-token",
            allow_cameras=True,
            state_file=str(tmp_path / "sh_state.json"),
            permissions_file=str(tmp_path / "sh_perms.json"),
            vision_analyzer=va,
            http_client_factory=lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(ha_handler)),
        )
        sync_res = await sh.sync_all()
        assert sync_res["synced"] is True
        assert sync_res["entities"] == 6
        assert sync_res["bridge_installed"] is True

        # Denied switch excluded from list & prompt_block; noisy power excluded; temp quantized to 0.5°C
        visible = sh.list_devices(include_denied=False)
        assert all(d["entity_id"] != "switch.secret" for d in visible)
        pb = sh.prompt_block()
        assert "Егор: home" in pb
        assert "22.5°C" in pb
        assert "Мощность" not in pb

        # Idempotent service call: identical idempotency_key hits REST only once
        r1 = await sh.call_service("light.desk", "turn_on", idempotency_key="idem-1")
        r2 = await sh.call_service("light.desk", "turn_on", idempotency_key="idem-1")
        assert r1["ok"] is True and r2.get("deduplicated") is True
        assert calls.count(("POST", "/api/services/homeassistant/turn_on")) == 1

        # Camera snapshot analyzes in RAM via VisionAnalyzer
        cam = await sh.analyze_camera_snapshot("camera.room", question="Кто в комнате?")
        assert "комнат" in cam["summary"].lower()

        # WS entity registry label update sets monika_deny dynamically
        await sh._handle_ws_message({
            "type": "result",
            "success": True,
            "result": [{"entity_id": "light.desk", "labels": ["monika_deny"]}],
        })
        assert sh.acl.can_read("light.desk") is False

        # ToolRegistry integration exposes 7 extra HA/Gateway tools when active
        reg = ToolRegistry(
            SecurityGuard("SAFE", str(tmp_path / "audit.log")),
            tmp_path / "notes",
            smarthome_provider=lambda: sh,
        )
        assert "ha_list_devices" in reg.names
        res_devs = await reg.execute("ha_list_devices", {"domain": "climate"})
        assert res_devs["count"] == 0

    asyncio.run(_run())


def test_capability_gateway_bounds_taint_and_outbox():
    gw = CapabilityGateway()
    oversized = {"type": "object", "properties": {"blob": {"type": "string", "description": "x" * 9000}}}
    assert gw.register("huge", "Too big", oversized, lambda a: a) is False
    assert gw.register("ext_mcp", "External search", {"type": "object"}, lambda a: {"q": a.get("q")}, tainted_source=True) is True

    async def _run():
        res = await gw.call("ext_mcp", {"q": "test"})
        assert res["tainted"] is True

    asyncio.run(_run())

    outbox = AsyncOutbox()
    tid = outbox.create("Run night scene")
    assert outbox.unresolved_count() == 1
    assert outbox.finish(tid, "done", {"ok": True}) is True
    # Terminal state is immutable
    assert outbox.finish(tid, "cancelled") is False
    assert outbox.unresolved_count() == 0


def test_smarthome_http_routes_and_config_validation(tmp_path):
    sh = HomeAssistantService(
        enabled=False,
        ha_url="http://192.168.0.40:8123",
        ha_token="",
        state_file=str(tmp_path / "sh.json"),
        permissions_file=str(tmp_path / "perms.json"),
    )
    app = FastAPI()
    app.include_router(smarthome_router(lambda: sh))
    client = TestClient(app)

    assert client.post("/api/smarthome/config", json={"ha_url": "ftp://bad"}).status_code == 422

    cfg_res = client.post("/api/smarthome/config", json={
        "enabled": True,
        "ha_url": "http://192.168.0.40:8123/",
        "allow_cameras": True,
    })
    assert cfg_res.status_code == 200
    assert cfg_res.json()["smarthome"]["ha_url"] == "http://192.168.0.40:8123"
    assert "ha_token" not in cfg_res.json()["smarthome"]

    # Protected lock rejected by dry-run / execute
    dry = client.post("/api/smarthome/test-action", json={"entity_id": "lock.door", "action": "toggle", "execute": False})
    assert dry.status_code == 200 and dry.json()["allowed"] is False

    exe = client.post("/api/smarthome/test-action", json={"entity_id": "lock.door", "action": "toggle", "execute": True})
    assert exe.status_code == 403

    # Replay of one-time approval returns 409 Conflict
    qid = sh.permission_gate.issue_question("lock.door", "control")
    assert client.post("/api/smarthome/approve", json={"question_id": qid, "scope": "session"}).status_code == 200
    assert client.post("/api/smarthome/approve", json={"question_id": qid, "scope": "session"}).status_code == 409


def test_ha_custom_component_syntax_and_json_valid():
    comp_dir = Path(__file__).resolve().parents[2] / "ha_custom_component" / "custom_components" / "monika_bridge"
    assert comp_dir.is_dir()
    for py_file in comp_dir.glob("*.py"):
        ast.parse(py_file.read_text(encoding="utf-8"))
    for json_file in comp_dir.rglob("*.json"):
        data = json.loads(json_file.read_text(encoding="utf-8"))
        assert isinstance(data, dict)


def test_yandex_station_play_media_and_brightness_normalization(tmp_path):
    sent_requests = []

    def ha_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        sent_requests.append((request.method, request.url.path, body))
        if request.url.path == "/api/states":
            return httpx.Response(200, json=[
                {"entity_id": "light.svet_backlight", "state": "on", "attributes": {"friendly_name": "Подсветка"}},
                {"entity_id": "media_player.yandex_station_m0pbdd400wa8tk", "state": "idle", "attributes": {"friendly_name": "Алиса"}},
            ])
        if request.url.path.startswith("/api/services/"):
            return httpx.Response(200, json=[])
        return httpx.Response(404)

    async def _run():
        sh = HomeAssistantService(
            enabled=True,
            ha_url="http://192.168.0.40:8123",
            ha_token="test-ha-token",
            state_file=str(tmp_path / "sh_state.json"),
            permissions_file=str(tmp_path / "sh_perms.json"),
            http_client_factory=lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(ha_handler)),
        )
        await sh.sync_all()

        reg = ToolRegistry(
            SecurityGuard("SAFE", str(tmp_path / "audit.log")),
            tmp_path / "notes",
            smarthome_provider=lambda: sh,
        )

        # 1. brightness_pct=200 -> converts safely to HA brightness=200
        res_light = await reg.execute("ha_control_device", {
            "entity_id": "light.svet_backlight",
            "action": "turn_on",
            "brightness_pct": 200,
        })
        assert res_light["ok"] is True
        light_calls = [r for r in sent_requests if r[1] == "/api/services/homeassistant/turn_on"]
        assert len(light_calls) == 1
        assert light_calls[0][2] == {"entity_id": "light.svet_backlight", "brightness": 200}

        # 2. Yandex Station play_media with omitted media_content_type defaults to "text"
        res_alice = await reg.execute("ha_control_device", {
            "entity_id": "media_player.yandex_station_m0pbdd400wa8tk",
            "action": "play_media",
            "media_content_id": "Егор, это Моника. Я рядом. Иди уже ко мне!",
        })
        assert res_alice["ok"] is True

        # 3. tts_say alias routes to media_player/play_media
        res_tts = await reg.execute("ha_control_device", {
            "entity_id": "media_player.yandex_station_m0pbdd400wa8tk",
            "action": "tts_say",
            "media_content_id": "Проверка связи",
        })
        assert res_tts["ok"] is True

        media_calls = [r for r in sent_requests if r[1] == "/api/services/media_player/play_media"]
        assert len(media_calls) == 2
        assert media_calls[0][2] == {
            "entity_id": "media_player.yandex_station_m0pbdd400wa8tk",
            "media_content_id": "Егор, это Моника. Я рядом. Иди уже ко мне!",
            "media_content_type": "text",
        }
        assert media_calls[1][2]["media_content_type"] == "text"

    asyncio.run(_run())
