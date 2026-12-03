"""Storage lifecycle: concurrent init, close/reopen, use after close."""
import asyncio

import pytest

from backend.memory.models import Fact
from backend.memory.sqlite_store import SQLiteMemoryStore


def make_store(tmp_path):
    return SQLiteMemoryStore(str(tmp_path / "life.db"), str(tmp_path / "diary"))


def test_concurrent_initialize_opens_one_connection(tmp_path):
    async def check():
        store = make_store(tmp_path)
        try:
            await asyncio.gather(*(store.initialize() for _ in range(5)))
            await store.remember_fact(Fact(content="единый факт"))
            recalled = await store.recall_facts("факт")
            assert len(recalled) == 1
        finally:
            await store.close()

    asyncio.run(check())


def test_close_then_initialize_again_works(tmp_path):
    async def check():
        store = make_store(tmp_path)
        await store.initialize()
        await store.remember_fact(Fact(content="до закрытия"))
        await store.close()

        await store.initialize()
        try:
            recalled = await store.recall_facts("закрытия")
            assert [item.fact.content for item in recalled] == ["до закрытия"]
        finally:
            await store.close()

    asyncio.run(check())


def test_write_after_close_reopens_automatically(tmp_path):
    async def check():
        store = make_store(tmp_path)
        await store.initialize()
        await store.close()

        # Lazy initialization must recover instead of returning a closed handle.
        await store.remember_fact(Fact(content="после закрытия"))
        try:
            assert await store.get_core_memory() is not None
        finally:
            await store.close()

    asyncio.run(check())


def test_close_is_idempotent(tmp_path):
    async def check():
        store = make_store(tmp_path)
        await store.initialize()
        await store.close()
        await store.close()
        assert store._db is None

    asyncio.run(check())


def test_failed_schema_leaves_no_half_open_connection(tmp_path, monkeypatch):
    async def check():
        store = make_store(tmp_path)

        async def boom():
            raise RuntimeError("schema failure")

        monkeypatch.setattr(store, "_initialize_schema", boom)
        with pytest.raises(RuntimeError):
            await store.initialize()
        assert store._db is None

        monkeypatch.undo()
        await store.initialize()
        try:
            assert await store.get_core_memory() is not None
        finally:
            await store.close()

    asyncio.run(check())
