"""End-to-end integration tests for wired Monika subsystems, auth guards, and tools."""
import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

import backend.main as main
from backend.agent.loop import AgentLoop
from backend.agent.mood_engine import MoodEngine
from backend.agent.tools_registry import ToolError, ToolRegistry
from backend.memory.models import CoreMemoryBlock
from backend.memory.reminders import ReminderStore
from backend.memory.sqlite_store import SQLiteMemoryStore
from backend.security.guard import FORBIDDEN_ACTIONS, PROFILES, SecurityGuard


def test_no_duplicate_http_routes_in_app():
    seen = set()
    duplicates = []
    for route in main.app.routes:
        if isinstance(route, APIRoute):
            for method in route.methods or set():
                key = (method, route.path)
                if key in seen:
                    duplicates.append(key)
                seen.add(key)
    assert duplicates == [], f"Duplicate HTTP routes found: {duplicates}"


def test_main_module_stays_concise():
    main_path = Path(main.__file__)
    line_count = len(main_path.read_text(encoding="utf-8").splitlines())
    assert line_count < 300, f"backend/main.py grew to {line_count} lines (limit <300)"


def test_api_token_protects_all_integrated_endpoints(monkeypatch, tmp_path):
    api_token = "integration-secret-api-token-0123456789abcdef"
    telemetry_token = "integration-secret-telemetry-token-0123456789"
    monkeypatch.setenv("MONIKA_API_TOKEN", api_token)
    monkeypatch.setenv("MONIKA_TELEMETRY_TOKEN", telemetry_token)
    monkeypatch.setattr(main.config.perception, "enabled", False)
    monkeypatch.setattr(main.config.autonomy, "idle_enabled", False)
    monkeypatch.setattr(main.config.autonomy, "telegram_enabled", False)

    store = SQLiteMemoryStore(str(tmp_path / "sec.db"), str(tmp_path / "diary"))
    monkeypatch.setattr(main, "memory_store", store)

    protected_gets = [
        "/dashboard",
        "/api/dashboard/overview",
        "/api/memory/facts",
        "/api/diary",
        "/api/audit",
        "/api/voice/status",
        "/api/mood",
        "/api/reminders",
        "/api/idle/status",
        "/api/bridges/telegram/status",
    ]

    with TestClient(main.app) as client:
        for path in protected_gets:
            assert client.get(path).status_code == 401, f"{path} was not protected by MONIKA_API_TOKEN"
            authed = client.get(path, headers={"Authorization": f"Bearer {api_token}"})
            assert authed.status_code == 200, f"{path} failed with valid API token: {authed.status_code}"

        # Vision endpoints use MONIKA_TELEMETRY_TOKEN and enforce allow_screenshots=False -> 403
        assert client.get("/api/perception/vision/status").status_code == 401
        vision_status = client.get(
            "/api/perception/vision/status",
            headers={"Authorization": f"Bearer {telemetry_token}"},
        )
        assert vision_status.status_code == 200
        assert vision_status.json()["enabled"] is False

        assert client.post(
            "/api/perception/vision",
            json={"image_base64": "AAAA"},
        ).status_code == 401
        assert client.post(
            "/api/perception/vision",
            json={"image_base64": "AAAA"},
            headers={"Authorization": f"Bearer {telemetry_token}"},
        ).status_code == 403


def test_reminder_tools_work_in_safe_profile_and_forbidden_remain_blocked(tmp_path):
    async def run():
        audit = tmp_path / "audit.log"
        guard = SecurityGuard("SAFE", str(audit))
        rstore = ReminderStore(tmp_path / "rem.db")
        await rstore.initialize()
        try:
            registry = ToolRegistry(guard, tmp_path / "notes", reminder_store=rstore)
            assert {"set_reminder", "list_reminders", "complete_reminder"} <= set(registry.names)

            created = await registry.execute("set_reminder", {"text": "Выпить воды вечером"})
            assert created["status"] == "created"
            rid = created["reminder"]["id"]

            listed = await registry.execute("list_reminders", {"status": "pending"})
            assert listed["count"] == 1
            assert listed["reminders"][0]["id"] == rid

            done = await registry.execute("complete_reminder", {"reminder_id": rid[:8]})
            assert done["completed"] is True

            after = await registry.execute("list_reminders", {"status": "pending"})
            assert after["count"] == 0

            for profile in PROFILES:
                pguard = SecurityGuard(profile, str(tmp_path / f"audit_{profile}.log"))
                for forbidden in FORBIDDEN_ACTIONS:
                    assert pguard.is_allowed(forbidden) is False
                    with pytest.raises(ToolError):
                        await ToolRegistry(pguard, tmp_path / "notes", reminder_store=rstore).execute(forbidden, {})
        finally:
            await rstore.close()

    asyncio.run(run())


def test_agent_loop_injects_mood_reminders_vision_and_welcome_back(tmp_path):
    async def run():
        store = AsyncMock()
        store.get_core_memory.return_value = CoreMemoryBlock(player_name="Егор", affection_level=500.0)
        store.get_tier0_digest.return_value = ""
        store.recall_facts.return_value = []
        store.get_recent_episodes.return_value = []
        store.record_episode.return_value = "ep-42"

        llm = AsyncMock()
        llm.generate.return_value = "[e:1eua] Конечно, милый, я всё помню!"

        rstore = ReminderStore(tmp_path / "loop_rem.db")
        await rstore.initialize()
        past_due = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        await rstore.add("Позвонить маме", due_at=past_due, source="chat")

        mood = MoodEngine()
        idle = MagicMock()
        idle.consume_welcome_back.return_value = "Я скучала по тебе, пока тебя не было!"
        vision = MagicMock()
        vision.prompt_block.return_value = "=== ВИЗУАЛЬНЫЙ КОНТЕКСТ ЭКРАНА ===\nОткрыт редактор кода."

        try:
            loop = AgentLoop(
                memory_store=store,
                llm_client=llm,
                consolidator=AsyncMock(),
                mood_engine=mood,
                reminders_store=rstore,
                idle_loop=idle,
                vision_analyzer=vision,
            )
            res = await loop.handle_message("Привет, люблю тебя!")
            assert res["response"]
            idle.record_activity.assert_called_once()
            idle.consume_welcome_back.assert_called_once()

            sys_prompt = llm.generate.await_args.args[0][0]["content"]
            assert "Открыт редактор кода." in sys_prompt
            assert "Позвонить маме" in sys_prompt
            assert "Я скучала по тебе" in sys_prompt
            assert "Настроение" in sys_prompt or "настроение" in sys_prompt.lower()
            await loop.shutdown()
        finally:
            await rstore.close()

    asyncio.run(run())
