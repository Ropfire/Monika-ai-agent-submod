"""Tests for Memory v3: Mem0 2-phase consolidation, bi-temporal queries, 1-hop graph, Russian FTS, and migration."""
import asyncio
from datetime import datetime, timedelta, timezone
import json
import sqlite3

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.dashboard.router import dashboard_router
from backend.memory.consolidator import MemoryConsolidator
from backend.memory.models import Fact
from backend.memory.sqlite_store import SQLiteMemoryStore


class _FakeLLM:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    async def generate(self, messages, temperature=0.1, max_tokens=900):
        self.calls += 1
        if self.responses:
            return self.responses.pop(0)
        return '{"facts": []}'


def test_legacy_db_migration_backfills_bi_temporal_and_scopes(tmp_path):
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.execute("""
        CREATE TABLE facts (
            id TEXT PRIMARY KEY,
            content TEXT NOT NULL,
            category TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'fact',
            importance REAL NOT NULL,
            confidence REAL NOT NULL,
            source TEXT NOT NULL,
            created_at TEXT NOT NULL,
            last_accessed TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            superseded_by TEXT,
            retract_reason TEXT,
            cue TEXT,
            tags_json TEXT NOT NULL
        )
    """)
    conn.execute("""
        INSERT INTO facts VALUES
        ('f-old', 'Игрок жил в Москве', 'location', 'fact', 0.8, 1.0, 'dialogue',
         '2026-01-01T10:00:00+00:00', '2026-06-01T10:00:00+00:00', 'superseded', 'f-new', NULL, 'Москва', '["location"]'),
        ('f-new', 'Игрок живёт в Сургуте', 'location', 'fact', 0.85, 1.0, 'dialogue',
         '2026-06-01T10:00:00+00:00', '2026-06-01T10:00:00+00:00', 'active', NULL, NULL, 'Сургут', '["location"]')
    """)
    conn.commit()
    conn.close()

    async def _run():
        store = SQLiteMemoryStore(str(db_path), str(tmp_path / "diary"))
        await store.initialize()
        active = await store.list_active_facts()
        assert len(active) == 1
        assert active[0].id == "f-new"
        assert active[0].scope == "user"
        assert active[0].valid_from is not None

        hist = await store.get_fact_history("f-new")
        assert [h.id for h in hist] == ["f-old", "f-new"]
        assert hist[0].valid_to is not None
        assert hist[1].valid_to is None
        await store.close()

    asyncio.run(_run())


def test_russian_prefix_fts_1hop_graph_and_point_in_time(tmp_path):
    async def _run():
        store = SQLiteMemoryStore(str(tmp_path / "mem.db"), str(tmp_path / "diary"))
        await store.initialize()

        t1 = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)
        t2 = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)

        f1 = Fact(
            id="fact-city-1",
            content="Игрок работал в Казани над графикой",
            category="career",
            kind="fact",
            scope="user",
            importance=0.8,
            created_at=t1,
            valid_from=t1,
            tags=["Казань"],
            entities=["Казань", "Движок"],
        )
        await store.remember_fact(f1)

        f2 = Fact(
            id="fact-city-2",
            content="Игрок переехал в Сургут и делает озвучку для Моники",
            category="career",
            kind="intent",
            scope="user",
            importance=0.85,
            created_at=t2,
            valid_from=t2,
            tags=["Сургут", "озвучка"],
            entities=["Сургут", "Моника"],
        )
        await store.supersede_fact("fact-city-1", f2)

        # Graph linked 1-hop fact sharing entity "Моника"
        f3 = Fact(
            id="fact-monika-tts",
            content="Проект использует локальную модель Qwen3-TTS на RTX 3060",
            category="projects",
            kind="procedural",
            scope="agent",
            importance=0.8,
            entities=["Моника", "Qwen3-TTS"],
        )
        await store.remember_fact(f3)
        await store.link_entities_for_fact(
            f3,
            edges=[{"source": "Моника", "relation": "использует", "target": "Qwen3-TTS"}],
        )

        # Russian case inflection: "озвучке Моники" matches "озвучка", and 1-hop pulls Qwen3-TTS
        res = await store.recall_facts("Расскажи про озвучке для Моники", limit=5)
        ids = [r.fact.id for r in res]
        assert "fact-city-2" in ids
        assert "fact-monika-tts" in ids
        tts_item = next(r for r in res if r.fact.id == "fact-monika-tts")
        assert tts_item.graph_boost == 1.0

        # Point-in-time query in April 2026 retrieves Казань instead of Сургут
        pit_res = await store.recall_facts(
            "где работал",
            limit=5,
            point_in_time=datetime(2026, 4, 1, 12, 0, tzinfo=timezone.utc),
        )
        pit_ids = [r.fact.id for r in pit_res]
        assert "fact-city-1" in pit_ids
        assert "fact-city-2" not in pit_ids

        # Tier-0 digest includes intent and procedural
        digest = await store.get_tier0_digest()
        assert "[intent]" in digest
        assert "[procedural]" in digest

        # Session pruning expires old session facts
        old_sess = Fact(
            id="sess-old",
            content="Сегодня устал после работы",
            scope="session",
            created_at=datetime.now(timezone.utc) - timedelta(hours=30),
        )
        await store.remember_fact(old_sess)
        pruned = await store.prune_expired_sessions(max_age_hours=24)
        assert pruned == 1

        bundle = await store.export_graphiti_snapshot()
        assert bundle["version"] == "graphiti-bundle-v1"
        assert bundle["counts"]["facts"] >= 4
        await store.close()

    asyncio.run(_run())


def test_mem0_two_phase_consolidation_budget_and_ops(tmp_path):
    async def _run():
        store = SQLiteMemoryStore(str(tmp_path / "mem0.db"), str(tmp_path / "diary"))
        await store.initialize()
        cons = MemoryConsolidator(store)

        # 0 LLM calls on nonverbal markers or tiny replies
        llm_zero = _FakeLLM([])
        await cons.process_turn("[player_idle]", "Хорошо", llm_client=llm_zero)
        assert llm_zero.calls == 0

        # 1 LLM call when Phase 1 returns no facts
        llm_one = _FakeLLM(['{"facts": []}'])
        await cons.process_turn("Как у тебя сегодня настроение?", "Отлично!", llm_client=llm_one)
        assert llm_one.calls == 1

        # Seed initial fact, then test UPDATE + ADD in <=2 LLM calls
        f_init = Fact(id="f-tea", content="Игрок любит чай", kind="preference", category="preferences", importance=0.7)
        await store.remember_fact(f_init)

        llm_two = _FakeLLM([
            json.dumps({
                "facts": [
                    {
                        "content": "Игрок предпочитает зелёный чай без сахара",
                        "kind": "preference",
                        "scope": "user",
                        "category": "preferences",
                        "importance": 0.85,
                        "entities": ["Зелёный чай"],
                    },
                    {
                        "content": "Игрок планирует дописать STT каскад на этой неделе",
                        "kind": "intent",
                        "scope": "user",
                        "category": "projects",
                        "importance": 0.8,
                        "entities": ["STT"],
                    },
                ]
            }, ensure_ascii=False),
            json.dumps({
                "decisions": [
                    {"idx": 0, "op": "UPDATE", "target_id": "f-tea", "merged_content": "Игрок любит зелёный чай без сахара"},
                    {"idx": 1, "op": "ADD", "target_id": None},
                ]
            }, ensure_ascii=False),
        ])
        saved = await cons.process_turn(
            "Я вообще обожаю зелёный чай без сахара, и на этой неделе планирую дописать STT каскад",
            "Запомнила!",
            llm_client=llm_two,
        )
        assert llm_two.calls == 2
        assert len(saved) == 2

        active = await store.list_active_facts()
        contents = [f.content for f in active]
        assert "Игрок любит зелёный чай без сахара" in contents
        assert "Игрок любит чай" not in contents
        assert any(f.kind == "intent" and "STT" in f.content for f in active)

        # Deduplication dry_run and apply
        dup1 = Fact(id="d1", content="Игрок пьёт утренний кофе с корицей", kind="procedural", importance=0.8)
        dup2 = Fact(id="d2", content="Игрок пьёт кофе с корицей по утрам", kind="procedural", importance=0.5)
        await store.remember_fact(dup1)
        await store.remember_fact(dup2)
        preview = await cons.deduplicate_active_facts(dry_run=True)
        assert preview["clusters_found"] >= 1
        applied = await cons.deduplicate_active_facts(dry_run=False)
        assert applied["duplicates_removed"] >= 1
        await store.close()

    asyncio.run(_run())


def test_dashboard_memory_v3_routes(tmp_path):
    async def _seed(store: SQLiteMemoryStore):
        await store.initialize()
        f1 = Fact(id="v1", content="Игрок учит Python", kind="intent", scope="user")
        f2 = Fact(id="v2", content="Игрок перешёл на Rust", kind="intent", scope="user")
        await store.remember_fact(f1)
        await store.supersede_fact("v1", f2)
        await store.remember_fact(Fact(id="ag1", content="Моника обещала не будить ночью", kind="rule", scope="agent"))

    store = SQLiteMemoryStore(str(tmp_path / "dash.db"), str(tmp_path / "diary"))
    asyncio.run(_seed(store))

    app = FastAPI()
    app.include_router(dashboard_router(lambda: {"memory_store": store}))
    client = TestClient(app)

    r_agent = client.get("/api/memory/facts?scope=agent")
    assert r_agent.status_code == 200 and r_agent.json()["count"] == 1

    r_hist = client.get("/api/memory/facts/v2/history")
    assert r_hist.status_code == 200
    assert [x["id"] for x in r_hist.json()["history"]] == ["v1", "v2"]

    r_dedup = client.post("/api/memory/deduplicate?dry_run=true")
    assert r_dedup.status_code == 200 and r_dedup.json()["dry_run"] is True

    r_exp = client.get("/api/memory/export-graphiti")
    assert r_exp.status_code == 200 and r_exp.json()["version"] == "graphiti-bundle-v1"

    asyncio.run(store.close())
