"""Replacement invariants, rollback and concurrency on isolated databases."""
import asyncio
import sqlite3

import pytest

from backend.memory.models import Fact
from backend.memory.sqlite_store import SQLiteMemoryStore


def test_replacement_rejects_invalid_ids_without_mutation(tmp_path):
    async def check():
        store = SQLiteMemoryStore(str(tmp_path / "facts.db"), str(tmp_path / "diary"))
        await store.initialize()
        try:
            original = Fact(content="старый факт")
            await store.remember_fact(original)
            with pytest.raises(ValueError):
                await store.supersede_fact(original.id, Fact(id=original.id, content="самозамещение"))
            with pytest.raises(ValueError):
                await store.supersede_fact("missing", Fact(content="осиротевший факт"))
            rows = await store.recall_facts("факт")
            assert [r.fact.content for r in rows] == ["старый факт"]
        finally:
            await store.close()
    asyncio.run(check())


def test_failed_insert_rolls_back_old_fact_update(tmp_path):
    async def check():
        store = SQLiteMemoryStore(str(tmp_path / "facts.db"), str(tmp_path / "diary"))
        await store.initialize()
        try:
            original = Fact(content="оригинал")
            collision = Fact(content="существующая запись")
            await store.remember_fact(original)
            await store.remember_fact(collision)
            with pytest.raises(sqlite3.IntegrityError):
                await store.supersede_fact(original.id, Fact(id=collision.id, content="перезапись"))
            rows = await store.recall_facts("", limit=10)
            assert {r.fact.content for r in rows} == {"оригинал", "существующая запись"}
        finally:
            await store.close()
    asyncio.run(check())


def test_competing_replacements_have_one_winner(tmp_path):
    async def check():
        store = SQLiteMemoryStore(str(tmp_path / "facts.db"), str(tmp_path / "diary"))
        await store.initialize()
        try:
            original = Fact(content="исходный")
            await store.remember_fact(original)
            replacements = [Fact(content="версия А"), Fact(content="версия Б")]
            results = await asyncio.gather(
                *(store.supersede_fact(original.id, fact) for fact in replacements),
                return_exceptions=True,
            )
            assert sum(isinstance(result, str) for result in results) == 1
            assert sum(isinstance(result, ValueError) for result in results) == 1
            active = await store.recall_facts("", limit=10)
            assert len(active) == 1
            winner = next(result for result in results if isinstance(result, str))
            assert active[0].fact.id == winner
            with sqlite3.connect(store.db_path) as db:
                assert db.execute("SELECT superseded_by FROM facts WHERE id=?", (original.id,)).fetchone()[0] == winner
                assert db.execute("SELECT COUNT(*) FROM facts").fetchone()[0] == 2
        finally:
            await store.close()
    asyncio.run(check())
