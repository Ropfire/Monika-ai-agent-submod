"""Perception samples are stored, queryable and prunable."""
import asyncio
from datetime import datetime, timedelta, timezone

from backend.memory.sqlite_store import SQLiteMemoryStore


def test_record_and_read_samples(tmp_path):
    async def check():
        store = SQLiteMemoryStore(str(tmp_path / "p.db"), str(tmp_path / "diary"))
        await store.initialize()
        try:
            await store.record_perception_sample({
                "kind": "game", "process": "factorio.exe", "title": "Factorio",
                "cpu_percent": 30.0, "memory_percent": 55.0,
                "on_ac_power": True, "battery_percent": 80,
            })
            rows = await store.get_recent_perception(limit=5)
            assert len(rows) == 1
            assert rows[0]["kind"] == "game"
            assert rows[0]["process"] == "factorio.exe"
            assert rows[0]["on_ac_power"] == 1
        finally:
            await store.close()
    asyncio.run(check())


def test_old_samples_are_pruned(tmp_path):
    async def check():
        store = SQLiteMemoryStore(str(tmp_path / "p.db"), str(tmp_path / "diary"))
        await store.initialize()
        try:
            old = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
            await store.record_perception_sample({"timestamp": old, "kind": "work"})
            await store.record_perception_sample({"kind": "game"})
            removed = await store.prune_perception(keep_days=7)
            assert removed == 1
            rows = await store.get_recent_perception(limit=10)
            assert [row["kind"] for row in rows] == ["game"]
        finally:
            await store.close()
    asyncio.run(check())
