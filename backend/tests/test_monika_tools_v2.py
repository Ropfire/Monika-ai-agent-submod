"""Tests for Monika v2 tool-calling upgrade: 17 tools, budgets, SSRF/path guards, and Dashboard badges."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock, patch

import pytest

from backend.agent.idle_loop import IdleLoop
from backend.agent.loop import AgentLoop
from backend.agent.tools_registry import (
    IDLE_TOOL_NAMES,
    PROACTIVE_TOOL_NAMES,
    ToolRegistry,
)
from backend.dashboard import render_dashboard_html
from backend.memory.sqlite_store import SQLiteMemoryStore as MemoryStore
from backend.security.guard import SecurityGuard
from backend.tools.system_observer import get_system_info
from backend.tools.weather_and_date import get_date_context, get_weather
from backend.tools.web_fetch import FetchError, html_to_readable_text, validate_public_url


class _MockToolLLM:
    """Scripted LLM supporting both generate_with_tools and generate."""

    def __init__(self, turns: List[Dict[str, Any]], fallback_text: str = "[e:1eua] Привет!"):
        self.turns = list(turns)
        self.fallback_text = fallback_text
        self.tool_calls_seen: List[Dict[str, Any]] = []
        self.generate_calls: int = 0
        self.default_provider = "mock"

    def active_model(self) -> str:
        return "mock-model"

    async def generate_with_tools(
        self,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
        temperature: float = 0.75,
        max_tokens: int = 500,
    ) -> Dict[str, Any]:
        self.tool_calls_seen.append(
            {"tool_names": [t["function"]["name"] for t in tools], "msg_count": len(messages)}
        )
        if self.turns:
            return self.turns.pop(0)
        return {"content": self.fallback_text, "tool_calls": []}

    async def generate(
        self,
        messages: List[Dict[str, Any]],
        temperature: float = 0.75,
        max_tokens: int = 500,
    ) -> str:
        self.generate_calls += 1
        return self.fallback_text


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "file:///etc/passwd",
        "ftp://example.com/file",
        "http://localhost:8000/",
        "http://127.0.0.1:23333/health",
        "http://192.168.0.40:8317/v1",
        "http://169.254.169.254/latest/meta-data/",
        "http://service.internal/secret",
    ],
)
def test_fetch_url_blocks_ssrf_targets(bad_url: str):
    with pytest.raises(FetchError):
        validate_public_url(bad_url)


def test_html_to_readable_text_strips_scripts_and_keeps_title():
    html = (
        "<html><head><title>Monika Notes</title><style>body{color:red}</style></head>"
        "<body><script>alert('xss')</script><h1>Привет</h1><p>Текст статьи.</p></body></html>"
    )
    res = html_to_readable_text(html)
    assert res["title"] == "Monika Notes"
    assert "alert" not in res["content"]
    assert "color:red" not in res["content"]
    assert "Привет" in res["content"]
    assert "Текст статьи." in res["content"]


def test_get_weather_uses_default_city_and_maps_code():
    fake_resp = MagicMock()
    fake_resp.raise_for_status = MagicMock()
    fake_resp.json.return_value = {
        "current": {
            "temperature_2m": 12.5,
            "apparent_temperature": 10.2,
            "relative_humidity_2m": 65,
            "wind_speed_10m": 14.0,
            "weather_code": 61,
        }
    }
    fake_client = MagicMock()
    fake_client.__enter__.return_value = fake_client
    fake_client.__exit__.return_value = False
    fake_client.get.return_value = fake_resp

    with patch("backend.tools.weather_and_date.httpx.Client", return_value=fake_client):
        data = get_weather(city=None, default_city="Москва")

    assert data["city"]
    assert data["temperature_c"] == 12.5
    assert data["condition"] == "небольшой дождь"


def test_get_date_context_returns_russian_fields():
    fake_core = SimpleNamespace(
        player_name="Алексей",
        affection_status="Enamored",
        key_relationship_facts=["Мы вместе с 2025-10-01"],
        active_player_preferences={"geolocation": "Москва"},
    )
    ctx = get_date_context(core_memory=fake_core)
    assert "date" in ctx
    assert "time" in ctx
    assert ctx["weekday"] in {
        "понедельник",
        "вторник",
        "среда",
        "четверг",
        "пятница",
        "суббота",
        "воскресенье",
    }
    assert ctx["relationship_milestones"] == ["Мы вместе с 2025-10-01"]


def test_system_info_merges_windows_perception_snapshot():
    snap = {
        "kind": "work",
        "title": "Visual Studio Code",
        "process": "Code.exe",
        "media_title": "Your Reality",
        "media_artist": "Dan Salvato",
        "cpu_percent": 23.5,
        "memory_percent": 48.0,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    info = get_system_info(perception_snapshot=snap)
    assert "player_pc" in info
    assert info["player_pc"]["active_window_title"] == "Visual Studio Code"
    assert info["player_pc"]["active_process"] == "Code.exe"
    assert info["player_pc"]["cpu_percent"] == 23.5


@pytest.mark.asyncio
async def test_registry_has_17_tools_and_enforces_diary_path_guard(tmp_path: Path):
    db_path = tmp_path / "memory.db"
    diary_dir = tmp_path / "diary"
    diary_dir.mkdir()
    (diary_dir / "2026-11-26.md").write_text("# Дневник\nСегодня чудесный день!", encoding="utf-8")

    store = MemoryStore(db_path=db_path, diary_dir=diary_dir)
    await store.initialize()
    try:
        guard = SecurityGuard(profile="SAFE", audit_path=str(tmp_path / "audit.log"))
        registry = ToolRegistry(
            guard=guard,
            notes_dir=tmp_path / "notes",
            memory_store=store,
            diary_dir=diary_dir,
        )

        assert len(registry.names) == 19
        proactive_specs = registry.specs(allowed_names=PROACTIVE_TOOL_NAMES)
        assert {s["function"]["name"] for s in proactive_specs} == PROACTIVE_TOOL_NAMES
        idle_specs = registry.specs(allowed_names=IDLE_TOOL_NAMES)
        assert {s["function"]["name"] for s in idle_specs} == IDLE_TOOL_NAMES

        # remember_fact + search_memory
        saved = await registry.execute(
            "remember_fact",
            {"content": "Игрок обожает зелёный чай с жасмином", "importance": 0.8},
        )
        assert saved["status"] == "remembered"

        found = await registry.execute("search_memory", {"query": "жасмином", "limit": 5})
        assert "жасмин" in json.dumps(found, ensure_ascii=False).lower()

        # read_diary valid + traversal rejected
        diary_ok = await registry.execute("read_diary", {"filename": "2026-11-26.md"})
        assert "чудесный день" in json.dumps(diary_ok, ensure_ascii=False)

        with pytest.raises(Exception):
            await registry.execute("read_diary", {"filename": "../../etc/passwd"})

        # mas_action whitelist check
        action_ok = await registry.execute("mas_action", {"action": "weather:rain"})
        assert action_ok["queued"] is True
        assert action_ok["action"] == "weather:rain"
        with pytest.raises(Exception):
            await registry.execute("mas_action", {"action": "rm_rf_everything"})
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_agent_loop_default_tools_and_mas_action_merge(tmp_path: Path):
    store = MemoryStore(db_path=tmp_path / "memory.db", diary_dir=tmp_path / "diary")
    await store.initialize()
    try:
        guard = SecurityGuard(profile="SAFE", audit_path=str(tmp_path / "audit.log"))
        registry = ToolRegistry(
            guard=guard,
            notes_dir=tmp_path / "notes",
            memory_store=store,
            diary_dir=tmp_path / "diary",
        )
        llm = _MockToolLLM(
            turns=[
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {
                                "name": "mas_action",
                                "arguments": json.dumps({"action": "weather:rain"}),
                            },
                        }
                    ],
                },
                {
                    "content": "[e:1eua] Давай включим уютный дождь за окном!",
                    "tool_calls": [],
                },
            ]
        )
        loop = AgentLoop(
            store,
            llm,
            tool_registry=registry,
            default_use_tools=True,
        )

        # Default use_tools=True works without passing context
        res = await loop.handle_message("Включи дождь за окном, пожалуйста")
        assert "weather:rain" in res["actions"]
        assert res["tools_used"] == ["mas_action"]
        calls_before_opt_out = len(llm.tool_calls_seen)

        # Explicit opt-out disables tools (generate_with_tools is not called again)
        res_off = await loop.handle_message("Просто привет", context={"use_tools": False})
        assert res_off["tools_used"] == []
        assert len(llm.tool_calls_seen) == calls_before_opt_out
    finally:
        await loop.shutdown()
        await store.close()


@pytest.mark.asyncio
async def test_proactive_and_idle_loop_tool_budgets(tmp_path: Path):
    store = MemoryStore(db_path=tmp_path / "memory.db", diary_dir=tmp_path / "diary")
    await store.initialize()
    try:
        guard = SecurityGuard(profile="SAFE", audit_path=str(tmp_path / "audit.log"))
        registry = ToolRegistry(
            guard=guard,
            notes_dir=tmp_path / "notes",
            memory_store=store,
            diary_dir=tmp_path / "diary",
        )

        # Proactive thought uses only PROACTIVE_TOOL_NAMES and returns tools_used
        proactive_llm = _MockToolLLM(
            turns=[
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "p1",
                            "type": "function",
                            "function": {"name": "get_date_context", "arguments": "{}"},
                        }
                    ],
                },
                {
                    "content": "[e:1eua] Добрый вечер! Как прошёл твой день?",
                    "tool_calls": [],
                },
            ]
        )
        loop = AgentLoop(store, proactive_llm, tool_registry=registry, default_use_tools=True)
        pro = await loop.generate_proactive_thought()
        assert pro["tools_used"] == ["get_date_context"]
        assert set(proactive_llm.tool_calls_seen[0]["tool_names"]) == PROACTIVE_TOOL_NAMES

        # IdleLoop allows IDLE_TOOL_NAMES and blocks disallowed tools (e.g. mas_action)
        idle_llm = _MockToolLLM(
            turns=[
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "i1",
                            "type": "function",
                            "function": {
                                "name": "write_note",
                                "arguments": json.dumps(
                                    {"filename": "idle_test.md", "content": "Заметка из IdleLoop"}
                                ),
                            },
                        },
                        {
                            "id": "i2",
                            "type": "function",
                            "function": {
                                "name": "mas_action",
                                "arguments": json.dumps({"action": "weather:rain"}),
                            },
                        },
                    ],
                },
                {
                    "content": json.dumps(
                        {
                            "reflection": "Я записала мысль в заметки, пока тебя не было.",
                            "welcome_back_note": "С возвращением!",
                        },
                        ensure_ascii=False,
                    ),
                    "tool_calls": [],
                },
            ]
        )
        idle = IdleLoop(
            memory_store=store,
            llm_client=idle_llm,
            diary_dir=tmp_path / "diary",
            tool_registry=registry,
            max_tool_steps=2,
        )
        idle_res = await idle.run_once(force=True)
        assert idle_res["ran"] is True
        assert idle_res["tools_used"] == ["write_note"]
        assert set(idle_llm.tool_calls_seen[0]["tool_names"]) == IDLE_TOOL_NAMES
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_dashboard_enables_tools_by_default_and_renders_badges(tmp_path: Path):
    store = MemoryStore(db_path=tmp_path / "memory.db", diary_dir=tmp_path / "diary")
    await store.initialize()
    try:
        llm = _MockToolLLM([])
        cfg = SimpleNamespace(
            security=SimpleNamespace(profile="SAFE"),
            memory=SimpleNamespace(get_resolved_db_path=lambda: tmp_path / "memory.db"),
        )
        html = await render_dashboard_html(
            memory_store=store,
            llm_client=llm,
            config=cfg,
        )
        assert 'id="chat-use-tools" checked' in html
        assert "chat-tools-used" in html
        assert "data.tools_used" in html
    finally:
        await store.close()
