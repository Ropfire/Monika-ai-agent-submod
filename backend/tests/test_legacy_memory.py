"""Synthetic legacy databases only; never open the user's memory.db."""
import asyncio
import sqlite3

from backend.memory.sqlite_store import SQLiteMemoryStore
from backend.memory.models import Fact
import pytest
from unittest.mock import AsyncMock


def create_legacy(path, with_link=False):
    with sqlite3.connect(path) as db:
        link = ", superseded_by TEXT" if with_link else ""
        db.execute("CREATE TABLE facts (id TEXT PRIMARY KEY, content TEXT NOT NULL, "
                   "category TEXT NOT NULL, importance REAL NOT NULL, confidence REAL NOT NULL, "
                   "source TEXT NOT NULL, created_at TEXT NOT NULL, last_accessed TEXT NOT NULL, "
                   "tags_json TEXT NOT NULL" + link + ")")
        db.execute("INSERT INTO facts (id,content,category,importance,confidence,source,created_at,last_accessed,tags_json) "
                   "VALUES ('old','старое предпочтение','general',0.8,1,'test',"
                   "'2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00','[]')")
        if with_link:
            db.execute("UPDATE facts SET superseded_by='new' WHERE id='old'")


def test_migrate_schema_without_superseded_column(tmp_path):
    path = tmp_path / "legacy.db"
    create_legacy(path)

    async def check():
        store = SQLiteMemoryStore(str(path), str(tmp_path / "diary"))
        try:
            await store.initialize()
            await store.remember_fact(Fact(content="новое знание"))
            # Lexical recall narrows candidates instead of returning every row.
            assert [item.fact.content for item in await store.recall_facts("знание")] == ["новое знание"]
            assert [item.fact.content for item in await store.recall_facts("предпочтение")] == ["старое предпочтение"]
        finally:
            await store.close()
    asyncio.run(check())


def test_legacy_superseded_fact_never_reappears(tmp_path):
    path = tmp_path / "linked.db"
    create_legacy(path, with_link=True)

    async def check():
        for _ in range(2):
            store = SQLiteMemoryStore(str(path), str(tmp_path / "diary"))
            try:
                await store.initialize()
                assert not await store.recall_facts("предпочтение")
                assert "старое предпочтение" not in await store.get_tier0_digest()
            finally:
                await store.close()
    asyncio.run(check())
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT status FROM facts WHERE id='old'").fetchone()[0] == "superseded"


def test_failed_initialize_releases_connection(tmp_path, monkeypatch):
    """A schema failure must not leave a half-open, uninitialized connection."""
    path = tmp_path / "broken.db"

    async def explode():
        raise RuntimeError("schema failure")

    async def check():
        store = SQLiteMemoryStore(str(path), str(tmp_path / "diary"))
        monkeypatch.setattr(store, "_initialize_schema", explode)
        with pytest.raises(RuntimeError):
            await store.initialize()
        assert store._db is None
        # A retry must be able to acquire the connection again.
        monkeypatch.undo()
        await store.initialize()
        try:
            assert await store.get_core_memory() is not None
        finally:
            await store.close()
    asyncio.run(check())

