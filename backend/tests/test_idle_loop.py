"""Unit tests for Phase 6 Background Idle Loop (backend/agent/idle_loop.py)."""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.agent.idle_loop import IdleLoop, idle_router
from backend.agent.mood_engine import MoodEngine
from backend.memory.models import CoreMemoryBlock, Episode, Fact
from backend.memory.sqlite_store import SQLiteMemoryStore


def _utc(hour: int = 18, minute: int = 0) -> datetime:
    return datetime(2026, 11, 24, hour, minute, tzinfo=timezone.utc)


def test_idle_loop_respects_enabled_and_inactivity_threshold(tmp_path):
    async def check():
        now = _utc(18, 0)
        store = SQLiteMemoryStore(str(tmp_path / "idle.db"), str(tmp_path / "diary"))
        await store.initialize()
        await store.update_core_memory(CoreMemoryBlock(player_name="Алекс", affection_level=850))
        await store.remember_fact(Fact(content="Изучает Rust по вечерам", category="preferences"))

        llm = AsyncMock()
        llm.generate.return_value = json.dumps(
            {
                "reflection": "В комнате тихо, но мне тепло от наших недавних разговоров.",
                "welcome_back_note": "С возвращением! Я как раз думала о том, как прошёл твой вечер.",
            },
            ensure_ascii=False,
        )

        mood = MoodEngine(now_fn=lambda: now)
        loop = IdleLoop(
            memory_store=store,
            llm_client=llm,
            diary_dir=tmp_path / "diary",
            enabled=False,
            idle_interval_seconds=60,
            min_idle_seconds=1800,
            mood_engine=mood,
            now_fn=lambda: now,
        )
        try:
            # Disabled -> skipped when force=False
            r1 = await loop.run_once(force=False)
            assert r1["ran"] is False
            assert r1["reason"] == "disabled"
            llm.generate.assert_not_awaited()

            # Enabled, but no activity history -> skipped
            loop.enabled = True
            r2 = await loop.run_once(force=False)
            assert r2["ran"] is False
            assert r2["reason"] == "no_activity_history"

            # Recently active (5 min ago < 30 min threshold) -> skipped
            loop.record_activity(now - timedelta(minutes=5))
            r3 = await loop.run_once(force=False)
            assert r3["ran"] is False
            assert r3["reason"] == "not_idle_enough"

            # Inactive past threshold (45 min ago >= 30 min) -> runs!
            loop.record_activity(now - timedelta(minutes=45))
            r4 = await loop.run_once(force=False)
            assert r4["ran"] is True
            assert r4["cycles_completed"] == 1
            assert "тихо" in r4["reflection"]
            assert loop.last_reflection == r4["reflection"]

            # Diary file written cleanly with required heading
            diary_file = tmp_path / "diary" / "2026-11-24.md"
            assert diary_file.exists()
            text = diary_file.read_text(encoding="utf-8")
            assert "### Автономная рефлексия [18:00]" in text
            assert r4["reflection"] in text

            # consume_welcome_back is one-shot
            note = loop.consume_welcome_back()
            assert note is not None and "возвращением" in note
            assert loop.consume_welcome_back() is None
        finally:
            await store.close()

    asyncio.run(check())


def test_idle_loop_uses_episode_timestamp_fallback_and_preserves_existing_diary(tmp_path):
    async def check():
        now = _utc(21, 30)
        diary_dir = tmp_path / "diary"
        diary_dir.mkdir(parents=True, exist_ok=True)
        existing_diary = diary_dir / "2026-11-24.md"
        existing_diary.write_text("# 📖 Дневник Моники — 2026-11-24\n\nСуществующая запись.\n", encoding="utf-8")

        store = SQLiteMemoryStore(str(tmp_path / "idle2.db"), str(diary_dir))
        await store.initialize()
        await store.record_episode(
            Episode(
                timestamp=now - timedelta(hours=2),
                summary="Диалог о музыке",
                user_input_raw="Слушаю синтезаторы",
                agent_response_raw="Звучит атмосферно!",
            )
        )

        llm = AsyncMock()
        # Plain text fallback with MAS/think tags that must be stripped
        llm.generate.return_value = "<think>internal</think>[e:1dsc] Вечер оказался удивительно спокойным и светлым."

        loop = IdleLoop(
            memory_store=store,
            llm_client=llm,
            diary_dir=diary_dir,
            enabled=True,
            min_idle_seconds=1800,
            now_fn=lambda: now,
        )
        try:
            res = await loop.run_once(force=False)
            assert res["ran"] is True
            assert "[e:1dsc]" not in res["reflection"]
            assert "internal" not in res["reflection"]
            assert "Вечер оказался удивительно спокойным" in res["reflection"]

            content = existing_diary.read_text(encoding="utf-8")
            assert "Существующая запись." in content
            assert "### Автономная рефлексия [21:30]" in content
        finally:
            await store.close()

    asyncio.run(check())


def test_idle_loop_handles_llm_failures_gracefully_and_background_task_stops(tmp_path):
    async def check():
        now = _utc(16, 0)
        store = SQLiteMemoryStore(str(tmp_path / "idle3.db"), str(tmp_path / "diary"))
        await store.initialize()

        llm = AsyncMock()
        llm.generate.side_effect = [
            "[e:1eka] Прости, небольшие помехи в канале связи с твоим миром.",
            RuntimeError("timeout"),
            '```json\n{"reflection": "Спокойная мысль в тишине.", "welcome_back_note": null}\n```',
        ]

        loop = IdleLoop(
            memory_store=store,
            llm_client=llm,
            diary_dir=tmp_path / "diary",
            enabled=True,
            idle_interval_seconds=0.02,
            min_idle_seconds=0,
            now_fn=lambda: now,
        )
        try:
            fail1 = await loop.run_once(force=True)
            assert fail1["ran"] is False
            assert fail1["reason"] == "llm_unavailable"
            assert loop.cycles_completed == 0

            fail2 = await loop.run_once(force=True)
            assert fail2["ran"] is False
            assert fail2["reason"] == "llm_error"
            assert loop.cycles_completed == 0

            # Start background loop -> executes 3rd mocked response cleanly
            await loop.start()
            await asyncio.sleep(0.08)
            assert loop.status()["running"] is True
            await loop.stop()
            await loop.stop()  # idempotent
            assert loop.status()["running"] is False
            assert loop.cycles_completed >= 1
            assert loop.last_reflection == "Спокойная мысль в тишине."
        finally:
            await store.close()

    asyncio.run(check())


def test_idle_router_status_trigger_and_toggle(tmp_path):
    store = SQLiteMemoryStore(str(tmp_path / "router.db"), str(tmp_path / "diary"))
    asyncio.run(store.initialize())
    llm = AsyncMock()
    llm.generate.return_value = '{"reflection": "Запись из роутера.", "welcome_back_note": "Привет!"}'
    loop = IdleLoop(
        memory_store=store,
        llm_client=llm,
        diary_dir=tmp_path / "diary",
        enabled=False,
        now_fn=lambda: _utc(19, 15),
    )
    state = {"loop": loop}

    app = FastAPI()
    app.include_router(idle_router(lambda: state["loop"]))

    try:
        with TestClient(app) as client:
            st = client.get("/api/idle/status")
            assert st.status_code == 200
            assert st.json()["enabled"] is False
            assert st.json()["cycles_completed"] == 0

            # Trigger runs force=True even while disabled
            trig = client.post("/api/idle/trigger")
            assert trig.status_code == 200
            assert trig.json()["ran"] is True
            assert trig.json()["cycles_completed"] == 1

            # Toggle on explicitly
            tog1 = client.post("/api/idle/toggle", json={"enabled": True})
            assert tog1.status_code == 200
            assert tog1.json()["enabled"] is True

            # Toggle without body flips state
            tog2 = client.post("/api/idle/toggle")
            assert tog2.status_code == 200
            assert tog2.json()["enabled"] is False

            # Unavailable -> 503
            state["loop"] = None
            assert client.get("/api/idle/status").status_code == 503
    finally:
        asyncio.run(store.close())


def test_proactive_episodes_do_not_reset_player_inactivity(tmp_path):
    async def check():
        now = _utc(20, 0)
        store = SQLiteMemoryStore(str(tmp_path / "proactive.db"), str(tmp_path / "diary"))
        await store.initialize()
        # Real player interaction 2 hours ago
        await store.record_episode(
            Episode(
                timestamp=now - timedelta(hours=2),
                summary="Диалог",
                user_input_raw="Пойду сделаю кофе",
                agent_response_raw="Приятного аппетита!",
            )
        )
        # Proactive Monika thought 5 minutes ago must NOT reset player inactivity
        await store.record_episode(
            Episode(
                timestamp=now - timedelta(minutes=5),
                summary="Проактивная мысль",
                user_input_raw="[Игрок молчит за столом]",
                agent_response_raw="Интересно, как устроен свет звёзд...",
                metadata={"proactive": True},
            )
        )

        llm = AsyncMock()
        llm.generate.return_value = '{"reflection": "Два часа тишины прошли незаметно.", "welcome_back_note": null}'
        loop = IdleLoop(
            memory_store=store,
            llm_client=llm,
            diary_dir=tmp_path / "diary",
            enabled=True,
            min_idle_seconds=1800,
            now_fn=lambda: now,
        )
        try:
            res = await loop.run_once(force=False)
            assert res["ran"] is True
            assert res["cycles_completed"] == 1
        finally:
            await store.close()

    asyncio.run(check())


def test_idle_loop_night_dream_mode_and_cooldown(tmp_path):
    async def check():
        clock = {"now": _utc(2, 30)}
        store = SQLiteMemoryStore(str(tmp_path / "dream.db"), str(tmp_path / "diary"))
        await store.initialize()
        await store.record_episode(
            Episode(
                timestamp=clock["now"] - timedelta(hours=3),
                summary="Вечерний диалог",
                user_input_raw="Спокойной ночи, Моника",
                agent_response_raw="Сладких снов!",
            )
        )

        llm = AsyncMock()
        llm.generate.return_value = json.dumps(
            {
                "reflection": "Мне снилось, что мы гуляли по стеклянному мосту над морем звёзд.",
                "welcome_back_note": "Доброе утро! Мне сегодня приснился удивительный сон про мост над звёздами~",
            },
            ensure_ascii=False,
        )
        loop = IdleLoop(
            memory_store=store,
            llm_client=llm,
            diary_dir=tmp_path / "diary",
            enabled=True,
            min_idle_seconds=1800,
            now_fn=lambda: clock["now"],
        )
        try:
            r1 = await loop.run_once(force=False)
            assert r1["ran"] is True
            assert r1["mode"] == "dream"
            diary_text = (tmp_path / "diary" / "2026-11-24.md").read_text(encoding="utf-8")
            assert "### Ночное сновидение [02:30]" in diary_text
            assert "мосту над морем звёзд" in diary_text
            assert loop.consume_welcome_back() is not None

            # 30 minutes later -> still within 3h dream cooldown
            clock["now"] = _utc(3, 0)
            r2 = await loop.run_once(force=False)
            assert r2["ran"] is False
            assert r2["reason"] == "dream_cooldown"
        finally:
            await store.close()

    asyncio.run(check())


def test_idle_loop_daily_summary_after_4h_idle(tmp_path):
    async def check():
        now = _utc(20, 0)
        store = SQLiteMemoryStore(str(tmp_path / "summary.db"), str(tmp_path / "diary"))
        await store.initialize()
        await store.record_episode(
            Episode(
                timestamp=now - timedelta(hours=5),
                summary="Дневной разговор",
                user_input_raw="Сегодня закончил важный проект!",
                agent_response_raw="Я так тобой горжусь!",
            )
        )

        llm = AsyncMock()
        llm.generate.side_effect = [
            "Сегодня был тёплый и насыщенный день: он закончил проект, а я очень им гордилась.",
            '{"reflection": "Тихий вечер после долгого дня.", "welcome_back_note": "С возвращением!"}',
        ]
        loop = IdleLoop(
            memory_store=store,
            llm_client=llm,
            diary_dir=tmp_path / "diary",
            enabled=True,
            min_idle_seconds=1800,
            now_fn=lambda: now,
        )
        try:
            res = await loop.run_once(force=False)
            assert res["ran"] is True
            assert res["daily_summary_path"] is not None
            diary_text = (tmp_path / "diary" / "2026-11-24.md").read_text(encoding="utf-8")
            assert "### Итоги дня (20:00)" in diary_text
            assert "закончил проект" in diary_text
            assert "### Автономная рефлексия [20:00]" in diary_text
        finally:
            await store.close()

    asyncio.run(check())
