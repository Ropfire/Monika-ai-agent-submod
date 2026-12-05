"""Tests for Windows PC Observer daemon, URL sanitization, adaptive rules, and new tools."""
import asyncio
import json

import httpx

from backend.agent.tools_registry import ToolRegistry
from backend.memory.sqlite_store import SQLiteMemoryStore
from backend.perception.transport import ClientSample
from backend.perception.vision import VisionAnalyzer
from backend.security.guard import SecurityGuard
from tools.pc_collectors import collect_full_telemetry, sanitize_url_for_telemetry
from tools.pc_observer import (
    ObserverConfig,
    PCObserverAgent,
    acquire_single_instance_lock,
    is_stop_requested,
    load_pairing_settings,
    read_pid_file,
    release_single_instance_lock,
    should_capture_vision,
)


def test_load_pairing_settings_supports_raw_token_and_kv(tmp_path):
    raw_file = tmp_path / "raw.txt"
    raw_file.write_text("# comment\nraw-token-0123456789abcdef0123456789abcdef\n", encoding="utf-8")
    assert load_pairing_settings(raw_file)["MONIKA_TELEMETRY_TOKEN"] == "raw-token-0123456789abcdef0123456789abcdef"

    kv_file = tmp_path / "kv.txt"
    kv_file.write_text("MONIKA_BASE_URL=http://192.168.0.40:23334\nMONIKA_TELEMETRY_TOKEN=kv-tok\n", encoding="utf-8")
    parsed = load_pairing_settings(kv_file)
    assert parsed["MONIKA_BASE_URL"] == "http://192.168.0.40:23334"
    assert parsed["MONIKA_TELEMETRY_TOKEN"] == "kv-tok"


def test_sanitize_url_for_telemetry_strips_secrets():
    assert sanitize_url_for_telemetry("https://github.com/org/repo/issues?token=SECRET#frag") == "github.com/org/repo/issues"
    assert sanitize_url_for_telemetry("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == "www.youtube.com/watch"
    assert sanitize_url_for_telemetry("not a url") is None


def test_collect_full_telemetry_matches_client_sample_schema():
    sample, _ = collect_full_telemetry(include_uia=False)
    validated = ClientSample.model_validate(sample)
    assert validated.system is not None


def test_should_capture_vision_gates():
    base_dir = {"enabled": True, "privacy_mode": False, "requested": False, "recommended_interval_seconds": 900}
    sample_work = {"window": {"process": "Code.exe", "title": "main.py"}, "idle_seconds": 10.0, "os_presence": "active"}
    assert should_capture_vision(directive=base_dir, sample=sample_work, now_mono=1000.0, last_capture_mono=0.0)[0] is True
    assert should_capture_vision(directive=base_dir, sample=sample_work, now_mono=1100.0, last_capture_mono=1000.0) == (False, "cooldown")

    # Games shorten interval to <=240s
    sample_game = {"window": {"process": "eldenring.exe", "title": "ELDEN RING"}, "steam_app_id": 1245620, "idle_seconds": 5.0, "os_presence": "active"}
    assert should_capture_vision(directive=base_dir, sample=sample_game, now_mono=1250.0, last_capture_mono=1000.0)[0] is True

    # Idle, locked, DDLC auto-skip, privacy_mode
    assert should_capture_vision(directive=base_dir, sample={**sample_work, "idle_seconds": 130.0}, now_mono=1000.0, last_capture_mono=0.0) == (False, "idle")
    assert should_capture_vision(directive=base_dir, sample={**sample_work, "os_presence": "locked"}, now_mono=1000.0, last_capture_mono=0.0) == (False, "os_locked")
    assert should_capture_vision(directive=base_dir, sample={**sample_work, "window": {"process": "DDLC.exe", "title": "MAS"}}, now_mono=1000.0, last_capture_mono=0.0) == (False, "mas_focused_auto_skip")
    assert should_capture_vision(directive=base_dir, sample=sample_work, now_mono=1000.0, last_capture_mono=0.0, local_privacy_mode=True) == (False, "privacy_mode")

    # Explicit requested bypasses cooldown and DDLC auto-skip
    req_dir = {**base_dir, "requested": True, "request_id": "abc123"}
    assert should_capture_vision(directive=req_dir, sample={**sample_work, "window": {"process": "DDLC.exe", "title": "MAS"}}, now_mono=1010.0, last_capture_mono=1000.0) == (True, "requested")


def test_pc_observer_tick_handles_directive_and_dhash():
    calls = []
    fake_jpeg = b"\xff\xd8\xff\xe0" + b"JPEGDATA" + b"\xff\xd9"

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/api/perception/client-heartbeat":
            req_flag = len([c for c in calls if c.endswith("client-heartbeat")]) == 1
            return httpx.Response(
                200,
                json={
                    "accepted": True,
                    "vision_directive": {
                        "enabled": True,
                        "privacy_mode": False,
                        "requested": req_flag,
                        "request_id": "req-1" if req_flag else None,
                        "recommended_interval_seconds": 300,
                        "consent_epoch": 1,
                    },
                },
            )
        if request.url.path == "/api/perception/vision":
            body = json.loads(request.content.decode("utf-8"))
            assert body["image_base64"].startswith("data:image/jpeg;base64,")
            return httpx.Response(200, json={"accepted": True, "summary": "Открыт браузер Firefox."})
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    cfg = ObserverConfig(base_url="http://localhost:23334", telemetry_token="tok", tray_enabled=False)
    agent = PCObserverAgent(
        cfg,
        http_client=client,
        collect_fn=lambda: (
            {"window": {"process": "firefox.exe", "title": "Docs"}, "idle_seconds": 2.0, "os_presence": "active"},
            {"fg_rect": (0, 0, 1920, 1080), "mas_rect": None, "fg_process": "firefox.exe"},
        ),
        capture_fn=lambda **kwargs: (fake_jpeg, 123456789, {"bytes": len(fake_jpeg)}),
    )

    r1 = agent.run_tick(now_mono=1000.0)
    assert r1["vision_sent"] is True
    assert "Открыт браузер" in r1["summary"]

    # Second tick shortly after must skip due to cooldown
    r2 = agent.run_tick(now_mono=1020.0)
    assert r2["vision_sent"] is False
    assert r2["reason"] == "cooldown"

    # Third tick past cooldown with identical dHash must skip due to dhash_unchanged
    r3 = agent.run_tick(now_mono=1350.0)
    assert r3["vision_sent"] is False
    assert r3["reason"].startswith("dhash_unchanged")
    client.close()


def test_tool_registry_screen_tools(tmp_path):
    async def _run():
        store = SQLiteMemoryStore(db_path=str(tmp_path / "m.db"), diary_dir=str(tmp_path / "d"))
        await store.initialize()
        await store.save_activity_session({
            "id": "sess-1",
            "app_key": "proc:blender.exe",
            "display_name": "Blender",
            "kind": "work",
            "started_at": "2026-12-04T10:00:00+00:00",
            "ended_at": "2026-12-04T10:25:00+00:00",
            "duration_seconds": 1500,
            "summary": "Blender (work, 25 мин) | Рендер сцены с Моникой",
        })
        va = VisionAnalyzer(allow_screenshots=False, state_file=str(tmp_path / "v.json"))
        reg = ToolRegistry(
            SecurityGuard("SAFE", str(tmp_path / "audit.log")),
            tmp_path / "d" / "notes",
            memory_store=store,
            vision_provider=lambda: va,
        )
        res_mem = await reg.execute("search_screen_memory", {"query": "Blender"})
        assert res_mem["count"] == 1
        assert res_mem["sessions"][0]["display_name"] == "Blender"

        res_glance = await reg.execute("request_screen_glance", {"reason": "Посмотреть экран"})
        assert res_glance["available"] is False
        await store.close()

    asyncio.run(_run())


def test_single_instance_lock_and_stop_file_exit(tmp_path, monkeypatch):
    import os

    pid_file = tmp_path / "obs.pid"
    stop_file = tmp_path / "obs.stop"

    # Live foreign PID blocks duplicate acquisition
    monkeypatch.setattr("tools.pc_observer.is_parent_alive", lambda pid: pid == 424242)
    pid_file.write_text(json.dumps({"pid": 424242, "parent_pid": None}), encoding="utf-8")
    assert acquire_single_instance_lock(pid_file, parent_pid=os.getpid()) is False

    # Stale dead PID is replaced atomically
    pid_file.write_text(json.dumps({"pid": 999999, "parent_pid": None}), encoding="utf-8")
    assert acquire_single_instance_lock(pid_file, parent_pid=os.getpid()) is True
    assert read_pid_file(pid_file) == os.getpid()

    # Release removes only our PID
    release_single_instance_lock(pid_file)
    assert not pid_file.exists()

    # Stop marker matching own PID triggers run_loop exit and fires on_exit
    monkeypatch.setattr("tools.pc_observer.is_parent_alive", lambda pid: True)
    stop_file.write_text(f"{os.getpid()}\n", encoding="utf-8")
    assert is_stop_requested(stop_file, own_pid=os.getpid()) is True

    exited = []
    client = httpx.Client(transport=httpx.MockTransport(lambda _req: httpx.Response(200, json={"accepted": True})))
    cfg = ObserverConfig(base_url="http://localhost:23334", telemetry_token="tok", tray_enabled=False, dry_run=True)
    agent = PCObserverAgent(
        cfg,
        http_client=client,
        collect_fn=lambda: ({"window": {"process": "Code.exe"}, "idle_seconds": 1.0, "os_presence": "active"}, {}),
        on_exit=lambda: exited.append(True),
        stop_file=stop_file,
    )
    agent.run_loop(once=False)
    client.close()
    assert exited == [True]
    assert agent.stop_event.is_set()
    assert agent.tick_count == 0
