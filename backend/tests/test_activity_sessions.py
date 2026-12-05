"""Tests for DwellStateTracker, ActivityGuessGate, ActivitySessionManager & screen_memory_fts."""
import asyncio

from backend.memory.sqlite_store import SQLiteMemoryStore
from backend.perception.attention_policy import ActivityGuessGate, DwellStateTracker, classify
from backend.perception.sessions import ActivitySessionManager


def test_classify_steam_and_gpu_fallback():
    assert classify({"window": {"process": "UnknownIndie.exe", "title": ""}, "steam_app_id": 730}) == "game"
    assert classify({"window": {"process": "UnknownBinary.exe", "title": "Scene"}, "gpu": {"util_percent": 72.0}}) == "game"
    assert classify({"window": {"process": "Code.exe", "title": "loop.py - Monika"}}) == "work"


def test_dwell_state_tracker_thresholds():
    tracker = DwellStateTracker()
    work_sample = {"window": {"process": "Code.exe", "title": "loop.py"}, "idle_seconds": 0.0}
    s0 = tracker.update(work_sample, "work", now_mono=100.0)
    assert s0["state"] == "work_warming"
    s1 = tracker.update(work_sample, "work", now_mono=195.0)
    assert s1["state"] == "focused_work"
    assert s1["tone"] == "concise"

    s2 = tracker.update({"window": {"process": "hl2.exe"}, "idle_seconds": 0.0}, "game", now_mono=200.0)
    assert s2["state"] == "gaming"
    assert s2["tone"] == "terse"

    video_sample = {
        "window": {"process": "chrome.exe", "title": "YouTube - Music"},
        "media": {"audible": True, "title": "Track"},
        "idle_seconds": 5.0,
    }
    tracker.update(video_sample, "browser", now_mono=300.0)
    s3 = tracker.update(video_sample, "browser", now_mono=430.0)
    assert s3["state"] == "focused_video"


def test_activity_guess_gate_backoff_and_reset():
    gate = ActivityGuessGate(base_seconds=60.0)
    assert gate.allow("focused_work", "work", now_mono=100.0) is True
    gate.record("focused_work", "work", now_mono=100.0)
    assert gate.allow("focused_work", "work", now_mono=130.0) is False
    assert gate.allow("focused_work", "work", now_mono=165.0) is True
    gate.record("focused_work", "work", now_mono=165.0)
    # 2nd guess doubles backoff to 120s
    assert gate.allow("focused_work", "work", now_mono=230.0) is False
    gate.reset_on_user_turn()
    assert gate.allow("focused_work", "work", now_mono=231.0) is True


def test_activity_session_lifecycle_and_sqlite_fts(tmp_path):
    async def _run():
        db_path = tmp_path / "mem.db"
        diary_dir = tmp_path / "diary"
        store = SQLiteMemoryStore(db_path=str(db_path), diary_dir=str(diary_dir))
        await store.initialize()

        mgr = ActivitySessionManager(
            store=store,
            diary_dir=diary_dir,
            pulsetime_seconds=90.0,
            grace_seconds=300.0,
            min_persist_minutes=10,
            proactive_cooldown_seconds=120,
        )

        t0 = 1000.0
        for step in range(13):
            mgr.ingest_sample(
                {
                    "window": {"process": "hl2.exe", "title": "Half-Life 2"},
                    "steam_app_id": 220,
                    "steam_game_name": "Half-Life 2",
                    "idle_seconds": 2.0,
                    "gpu": {"util_percent": 75.0},
                    "uia": {"active_panel_text": "Ravenholm"},
                },
                kind="game",
                dwell_info={"state": "gaming"},
                now_mono=t0 + step * 60.0,
            )

        assert mgr.attach_vision_note("Игрок проходит уровень Рейвенхольм в Half-Life 2.") is True
        assert mgr.attach_vision_note("Игрок проходит уровень Рейвенхольм в Half-Life 2!") is False

        pb = mgr.prompt_block(now_mono=t0 + 12 * 60.0)
        assert "Half-Life 2" in pb
        assert "Рейвенхольм" in pb

        hint = mgr.peek_proactive_hint(now_mono=t0 + 12 * 60.0)
        assert hint is not None and "Half-Life 2" in hint
        mgr.mark_proactive_spoken(now_mono=t0 + 12 * 60.0)
        assert mgr.peek_proactive_hint(now_mono=t0 + 12 * 60.0 + 30.0) is None

        persisted = await mgr.flush_ended_sessions(now_mono=t0 + 12 * 60.0 + 350.0)
        assert persisted == 1

        rows = await store.search_screen_memory("Рейвенхольм", limit=5)
        assert len(rows) == 1
        assert rows[0]["display_name"] == "Half-Life 2"

        facts = await store.recall_facts("Half-Life 2", limit=5)
        assert any("Half-Life 2" in item.fact.content for item in facts)
        assert list(diary_dir.glob("*.md"))

        await store.close()

    asyncio.run(_run())
