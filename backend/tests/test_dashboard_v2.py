"""Comprehensive tests for Web Dashboard v2 (`backend/dashboard/`)."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest

from backend.dashboard import (
    dashboard_router,
    render_dashboard_html,
    resolve_safe_diary_path,
)
from backend.memory.models import CoreMemoryBlock, Episode
from backend.memory.sqlite_store import SQLiteMemoryStore


class FakeLLM:
    def __init__(self, provider: str = "cliproxy", model: str = "deepseek-v4.1-flash-1017-kinetic"):
        self.default_provider = provider
        self._model = model

    def active_model(self):
        return self._model


class FakeMoodEngine:
    def snapshot(self):
        return {
            "valence": 0.65,
            "energy": 0.78,
            "affection_warmth": 0.91,
            "label": "нежная и бодрая",
        }


class FakeVoiceService:
    def __init__(self, silent_mode: bool = False):
        self.silent_mode = silent_mode
        self.fish_audio_url = "http://192.168.0.9:7860/v1/tts"
        self.stt_backend = "faster-whisper"
        self._cache = {"a": b"RIFF"}


class FakeIdleLoop:
    def status(self):
        return {
            "enabled": True,
            "cycles_completed": 3,
            "last_reflection": "Сегодня мы долго обсуждали архитектуру памяти.",
            "welcome_back_note": "С возвращением!",
        }


class FakeRemindersStore:
    def __init__(self, items=None):
        self._items = items or []

    async def list_reminders(self, status: str = "pending", limit: int = 50):
        return [r for r in self._items if r.get("status", "pending") == status][:limit]


class FakePerception:
    source_mode = "client"

    def latest(self):
        return {
            "kind": "work",
            "process": "code.exe",
            "title": "Monika AI Agent",
            "cpu_percent": 18.5,
            "memory_percent": 52.0,
        }

    def latest_text(self):
        return "работает в code.exe; нагрузка: CPU 19%, память 52%"


class FakeTelegramBridge:
    def status(self):
        return {"running": True, "allowed_users_count": 1}


def _make_store(tmp_path: Path) -> SQLiteMemoryStore:
    store = SQLiteMemoryStore(
        db_path=str(tmp_path / "memory.db"),
        diary_dir=str(tmp_path / "memory_diary"),
    )
    asyncio.run(store.initialize())
    return store


def _make_app(deps_provider) -> FastAPI:
    app = FastAPI()
    app.include_router(dashboard_router(deps_provider))
    return app


# === 1. XSS Escaping & Compatibility with test_dashboard_escape.py ===

def test_render_dashboard_html_js_and_html_xss_safety():
    hostile = "О'Нил\\ \n <script>"
    hostile_breakout = '</script><img src=x onerror="alert(1)">'

    class MinimalFakeStore:
        async def get_core_memory(self):
            return CoreMemoryBlock(
                player_name=hostile,
                affection_level=7916.85,
                affection_status=hostile_breakout,
                monika_mood="<b>evil</b>",
                key_relationship_facts=["<script>bad()</script>"],
                active_player_preferences={"<svg>": "<script>x</script>"},
            )

        async def get_recent_episodes(self, limit=10):
            return [
                Episode(
                    summary="test",
                    user_input_raw="<img src=x onerror=alert(2)>",
                    agent_response_raw="<script>alert(3)</script>",
                    mas_expression="<1eua>",
                )
            ]

    body = asyncio.run(
        render_dashboard_html(
            memory_store=MinimalFakeStore(),
            llm_client=FakeLLM(model="<script>model</script>"),
        )
    )

    expected = json.dumps(hostile, ensure_ascii=False).replace("<", "\\u003c")
    assert ("player_name: " + expected) in body
    assert "&lt;script&gt;" in body
    assert "&lt;/script&gt;&lt;img" in body
    assert "<script>bad()</script>" not in body
    assert "<script>alert(3)</script>" not in body
    assert "<img src=x onerror=alert(2)>" not in body
    assert "<script>model</script>" not in body


def test_dashboard_no_hardcoded_personal_data_or_cdn_and_dynamic_badges(tmp_path):
    store = _make_store(tmp_path)
    try:
        asyncio.run(
            store.update_core_memory(
                CoreMemoryBlock(
                    player_name="Алекс",
                    affection_level=420.5,
                    affection_status="AFFECTIONATE",
                    key_relationship_facts=[],
                )
            )
        )
        app = _make_app(lambda: {"memory_store": store, "llm_client": FakeLLM()})
        with TestClient(app) as client:
            resp = client.get("/dashboard")
            assert resp.status_code == 200
            html_empty = resp.text

            # Zero hardcoded names, static badges, or external CDNs
            assert "Егор" not in html_empty
            assert "5+ лет вместе" not in html_empty
            assert "Promise Ring" not in html_empty
            assert "Вех отношений:" not in html_empty
            assert "https://" not in html_empty
            assert "http://" not in html_empty
            assert "<script src=" not in html_empty

            # All 5 interactive tabs & key controls present
            for marker in (
                'id="tab-chat"',
                'id="tab-memory"',
                'id="tab-diary"',
                'id="tab-monitor"',
                'id="tab-quiz"',
                'id="chat-use-tools"',
                'id="chat-silent-mode"',
                'id="idle-trigger-btn"',
                'id="reminder-text"',
                'id="audit-table-body"',
            ):
                assert marker in html_empty

            # Now populate key_relationship_facts and verify dynamic badges appear
            asyncio.run(
                store.update_core_memory(
                    CoreMemoryBlock(
                        player_name="Алекс",
                        affection_level=420.5,
                        affection_status="LOVE",
                        key_relationship_facts=[
                            "Подарил Promise Ring весной",
                            "Отпраздновали годовщину",
                        ],
                    )
                )
            )
            resp2 = client.get("/dashboard")
            assert resp2.status_code == 200
            assert "Promise Ring" in resp2.text
            assert "Вех отношений: 2" in resp2.text
            assert "5+ лет вместе" not in resp2.text
            assert "Егор" not in resp2.text
    finally:
        asyncio.run(store.close())


# === 2. Facts Browse, Search, Add & Retract Endpoints ===

def test_memory_facts_add_list_search_and_retract(tmp_path):
    store = _make_store(tmp_path)
    try:
        app = _make_app(lambda: {"memory_store": store, "llm_client": FakeLLM()})
        with TestClient(app) as client:
            # Add two facts
            r1 = client.post(
                "/api/memory/facts",
                json={
                    "content": "Игрок обожает зелёный чай сенча по утрам",
                    "kind": "preference",
                    "category": "preferences",
                    "importance": 0.85,
                },
            )
            assert r1.status_code == 200
            f1_id = r1.json()["id"]
            assert f1_id

            r2 = client.post(
                "/api/memory/facts",
                json={
                    "content": "Никогда не использовать жёсткий сарказм ночью",
                    "kind": "rule",
                    "category": "relationships",
                    "importance": 0.95,
                },
            )
            assert r2.status_code == 200
            f2_id = r2.json()["id"]

            # Reject whitespace-only content
            bad_post = client.post("/api/memory/facts", json={"content": "   "})
            assert bad_post.status_code == 400

            # Browse all active facts (no q -> list_active_facts)
            listed = client.get("/api/memory/facts")
            assert listed.status_code == 200
            body = listed.json()
            assert body["count"] == 2
            ids = {item["id"] for item in body["facts"]}
            assert {f1_id, f2_id} == ids

            # Filter by kind
            rules_only = client.get("/api/memory/facts?kind=rule")
            assert rules_only.status_code == 200
            assert rules_only.json()["count"] == 1
            assert rules_only.json()["facts"][0]["id"] == f2_id

            # Invalid kind rejected
            assert client.get("/api/memory/facts?kind=invalid_kind").status_code == 400

            # Search with q -> recall_facts (includes score)
            searched = client.get("/api/memory/facts", params={"q": "зелёный чай сенча"})
            assert searched.status_code == 200
            s_facts = searched.json()["facts"]
            assert len(s_facts) >= 1
            assert s_facts[0]["id"] == f1_id
            assert "score" in s_facts[0]

            # Retract fact 1
            retracted = client.post(
                f"/api/memory/facts/{f1_id}/retract",
                json={"reason": "Перешёл на кофе"},
            )
            assert retracted.status_code == 200
            assert retracted.json()["retracted"] is True

            # Retracted fact disappears from active list & search
            after_list = client.get("/api/memory/facts").json()
            assert after_list["count"] == 1
            assert after_list["facts"][0]["id"] == f2_id

            after_search = client.get("/api/memory/facts", params={"q": "сенча"}).json()
            assert all(item["id"] != f1_id for item in after_search["facts"])

            # Retract unknown ID -> 404
            assert client.post("/api/memory/facts/nonexistent-id/retract", json={"reason": "test"}).status_code == 404
    finally:
        asyncio.run(store.close())


# === 3. Diary Listing & Strict Path-Traversal Rejection ===

def test_diary_listing_and_reading(tmp_path):
    store = _make_store(tmp_path)
    diary_dir = Path(store.diary_dir)
    notes_dir = diary_dir / "notes"
    notes_dir.mkdir(parents=True, exist_ok=True)

    (diary_dir / "2026-11-24.md").write_text("# Дневник\nСегодня отличный день.", encoding="utf-8")
    (notes_dir / "books.md").write_text("# Книги\nПрочитать новую повесть.", encoding="utf-8")
    # Hidden / non-markdown files must never be exposed
    (diary_dir / ".hidden.md").write_text("secret", encoding="utf-8")
    (diary_dir / "raw.txt").write_text("not md", encoding="utf-8")

    try:
        app = _make_app(lambda: {"memory_store": store})
        with TestClient(app) as client:
            listing = client.get("/api/diary")
            assert listing.status_code == 200
            payload = listing.json()
            names = {f["filename"] for f in payload["files"]}
            assert names == {"2026-11-24.md", "notes/books.md"}
            assert len(payload["diary"]) == 1
            assert len(payload["notes"]) == 1

            # Read diary file
            d_resp = client.get("/api/diary/2026-11-24.md")
            assert d_resp.status_code == 200
            assert d_resp.json()["kind"] == "diary"
            assert "отличный день" in d_resp.json()["content"]

            # Read note file
            n_resp = client.get("/api/diary/notes/books.md")
            assert n_resp.status_code == 200
            assert n_resp.json()["kind"] == "note"
            assert "новую повесть" in n_resp.json()["content"]

            # Nonexistent valid markdown file -> 404
            assert client.get("/api/diary/2099-01-01.md").status_code == 404
    finally:
        asyncio.run(store.close())


@pytest.mark.parametrize(
    "bad_path",
    [
        "../etc/passwd",
        "..\\config.yaml",
        "../secret.md",
        "notes/../../config.yaml",
        "notes\\..\\2026-11-24.md",
        "/etc/passwd",
        "C:\\Windows\\win.ini",
        "notes/sub/deep.md",
        "other/file.md",
        ".hidden.md",
        "notes/.secret.md",
        "raw.txt",
        "2026-11-24.md\x00.txt",
        "",
    ],
)
def test_diary_resolve_blocks_path_traversal(tmp_path, bad_path):
    diary_dir = tmp_path / "memory_diary"
    (diary_dir / "notes").mkdir(parents=True)
    (tmp_path / "secret.md").write_text("TOP SECRET", encoding="utf-8")
    (tmp_path / "config.yaml").write_text("api_key: secret", encoding="utf-8")

    with pytest.raises(HTTPException) as exc_info:
        resolve_safe_diary_path(diary_dir, bad_path)
    assert exc_info.value.status_code in (400, 403)


def test_diary_http_endpoints_reject_traversal_and_symlinks(tmp_path, monkeypatch):
    store = _make_store(tmp_path)
    diary_dir = Path(store.diary_dir)
    (diary_dir / "notes").mkdir(parents=True, exist_ok=True)
    (tmp_path / "config.yaml").write_text("api_key: secret", encoding="utf-8")
    (diary_dir / "escape.md").write_text("placeholder", encoding="utf-8")

    try:
        app = _make_app(lambda: {"memory_store": store})
        with TestClient(app) as client:
            for raw_url in (
                "/api/diary/%2e%2e%2fetc%2fpasswd",
                "/api/diary/..%5cconfig.yaml",
                "/api/diary/..\\config.yaml",
                "/api/diary/notes/..%2f..%2fconfig.yaml",
                "/api/diary/raw.txt",
                "/api/diary/.hidden.md",
                "/api/diary/notes/sub/file.md",
            ):
                resp = client.get(raw_url)
                assert resp.status_code in (400, 403), f"Expected 400/403 for {raw_url}, got {resp.status_code}"

            # Simulate symlink inside diary directory (OS-independent even without Win symlink privs)
            orig_is_symlink = Path.is_symlink

            def fake_is_symlink(self):
                if self.name == "escape.md":
                    return True
                return orig_is_symlink(self)

            monkeypatch.setattr(Path, "is_symlink", fake_is_symlink)
            sym_resp = client.get("/api/diary/escape.md")
            assert sym_resp.status_code == 403
            # Listing also hides symlinks
            assert all(f["filename"] != "escape.md" for f in client.get("/api/diary").json()["files"])
    finally:
        asyncio.run(store.close())


# === 4. Audit Log Tailing ===

def test_audit_log_tail_and_filtering(tmp_path):
    audit_file = tmp_path / "audit.log"
    app = _make_app(lambda: {"audit_log_path": audit_file})

    with TestClient(app) as client:
        # Missing file handled gracefully
        empty = client.get("/api/audit")
        assert empty.status_code == 200
        assert empty.json()["path_exists"] is False
        assert empty.json()["entries"] == []

        # Write 5 JSONL entries + 1 malformed line
        lines = [
            json.dumps({"ts": "2026-11-24T10:00:01Z", "profile": "SAFE", "action": "read_file", "allowed": True, "params": {"path": "a.txt"}}),
            json.dumps({"ts": "2026-11-24T10:00:02Z", "profile": "SAFE", "action": "run_shell", "allowed": False, "params": {"cmd": "rm"}}),
            "not-valid-json-line",
            json.dumps({"ts": "2026-11-24T10:00:03Z", "profile": "SAFE", "action": "search_web", "allowed": True, "params": {"q": "tea"}}),
            json.dumps({"ts": "2026-11-24T10:00:04Z", "profile": "SAFE", "action": "write_note", "allowed": True, "params": {"title": "note1"}}),
            json.dumps({"ts": "2026-11-24T10:00:05Z", "profile": "SAFE", "action": "delete_file", "allowed": False, "params": {"path": "x"}}),
        ]
        audit_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

        # Tail last 3 entries (newest first)
        tailed = client.get("/api/audit?limit=3")
        assert tailed.status_code == 200
        data = tailed.json()
        assert data["path_exists"] is True
        assert data["count"] == 3
        assert [e["action"] for e in data["entries"]] == ["delete_file", "write_note", "search_web"]

        # Filter blocked only
        blocked = client.get("/api/audit?allowed=false")
        assert blocked.status_code == 200
        assert [e["action"] for e in blocked.json()["entries"]] == ["delete_file", "run_shell"]

        # Filter by action substring
        notes = client.get("/api/audit?action=note")
        assert notes.status_code == 200
        assert notes.json()["count"] == 1
        assert notes.json()["entries"][0]["action"] == "write_note"


# === 5. Overview JSON Endpoint ===

def test_dashboard_overview_full_and_minimal(tmp_path):
    store = _make_store(tmp_path)
    (Path(store.diary_dir) / "2026-11-24.md").write_text("# Day 1", encoding="utf-8")
    try:
        asyncio.run(
            store.update_core_memory(
                CoreMemoryBlock(player_name="Тестер", affection_level=1500.0, affection_status="LOVE")
            )
        )
        asyncio.run(store.record_episode(Episode(summary="ep1", user_input_raw="hi", agent_response_raw="hello")))

        # Test object-style deps_provider with all optional subsystems populated
        deps_obj = SimpleNamespace(
            memory_store=store,
            llm_client=FakeLLM(),
            config=None,
            perception_service=FakePerception(),
            voice_service=FakeVoiceService(silent_mode=False),
            idle_loop=FakeIdleLoop(),
            mood_engine=FakeMoodEngine(),
            reminders_store=FakeRemindersStore([{"id": "1", "text": "Позвонить", "status": "pending"}]),
            telegram_bridge=FakeTelegramBridge(),
            audit_log_path=tmp_path / "audit.log",
        )
        app = _make_app(lambda: deps_obj)
        with TestClient(app) as client:
            # Add one fact via API first
            assert client.post("/api/memory/facts", json={"content": "Любит Python"}).status_code == 200

            resp = client.get("/api/dashboard/overview")
            assert resp.status_code == 200
            ov = resp.json()
            assert ov["status"] == "ok"
            assert ov["core_memory"]["player_name"] == "Тестер"
            assert ov["llm"]["provider"] == "cliproxy"
            assert ov["llm"]["active_model"] == "deepseek-v4.1-flash-1017-kinetic"
            assert ov["mood"]["available"] is True
            assert ov["mood"]["label"] == "нежная и бодрая"
            assert ov["voice"]["available"] is True
            assert ov["voice"]["silent_mode"] is False
            assert ov["idle"]["available"] is True
            assert ov["idle"]["cycles_completed"] == 3
            assert ov["telegram"]["running"] is True
            assert ov["perception"]["available"] is True
            assert ov["perception"]["latest"]["process"] == "code.exe"
            assert ov["counts"] == {"facts": 1, "episodes": 1, "reminders": 1, "diary_files": 1}

        # Test minimal deps_provider (all optional subsystems omitted / None)
        minimal_app = _make_app(lambda: {"memory_store": store, "llm_client": FakeLLM()})
        with TestClient(minimal_app) as client:
            ov2 = client.get("/api/dashboard/overview").json()
            assert ov2["mood"]["available"] is False
            assert ov2["voice"]["available"] is False
            assert ov2["voice"]["silent_mode"] is True
            assert ov2["idle"]["available"] is False
            assert ov2["perception"]["available"] is False
            assert ov2["counts"]["reminders"] == 0
    finally:
        asyncio.run(store.close())


def test_dashboard_router_works_with_app_runtime_proxy_and_raw_js_escapes(tmp_path):
    from backend.api.deps import AppRuntime

    store = _make_store(tmp_path)
    try:
        holder = SimpleNamespace(
            config=SimpleNamespace(
                llm=SimpleNamespace(default_provider="cliproxy"),
                memory=SimpleNamespace(get_resolved_diary_dir=lambda: Path(store.diary_dir)),
                security=SimpleNamespace(get_resolved_audit_log=lambda: tmp_path / "audit.log"),
                perception=SimpleNamespace(enabled=False, source_mode="client"),
            ),
            memory_store=store,
            llm_client=FakeLLM(),
            perception_service=None,
            voice_service=FakeVoiceService(silent_mode=True),
            mood_engine=FakeMoodEngine(),
            idle_loop=FakeIdleLoop(),
            reminders_store=None,
            telegram_bridge=None,
        )
        runtime = AppRuntime(holder)
        app = _make_app(lambda: runtime)
        with TestClient(app) as client:
            html_resp = client.get("/dashboard")
            assert html_resp.status_code == 200
            # Verify raw string escapes in inline JS were not eaten by Python
            assert r"split(/\r?\n/)" in html_resp.text
            assert r"out.join('\n')" in html_resp.text

            ov = client.get("/api/dashboard/overview").json()
            assert ov["mood"]["available"] is True
            assert ov["voice"]["silent_mode"] is True
            assert ov["idle"]["cycles_completed"] == 3

            # Empty body on retract uses default reason cleanly
            created = client.post("/api/memory/facts", json={"content": "Тестовый факт"}).json()
            retracted = client.post(f"/api/memory/facts/{created['id']}/retract")
            assert retracted.status_code == 200
            assert retracted.json()["retracted"] is True
    finally:
        asyncio.run(store.close())
