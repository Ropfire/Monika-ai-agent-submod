"""Diary day selection and headings use the same UTC clock as episodes."""
import asyncio
from datetime import datetime, timezone, timedelta
from pathlib import Path

from backend.memory.models import Episode
from backend.memory.sqlite_store import SQLiteMemoryStore
import backend.memory.sqlite_store as module


def test_default_diary_day_does_not_use_host_local_date(tmp_path, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return cls(2026, 11, 8, 0, 10)
            return cls(2026, 11, 7, 19, 10, tzinfo=timezone.utc).astimezone(tz)

    async def check():
        store = SQLiteMemoryStore(str(tmp_path / 'memory.db'), str(tmp_path / 'diary'))
        await store.initialize()
        try:
            await store.record_episode(Episode(summary='UTC boundary', timestamp=datetime(2026, 11, 7, 19, 10, tzinfo=timezone.utc)))
            monkeypatch.setattr(module, 'datetime', Clock)
            path = Path(await store.export_diary_markdown())
            assert path.name == '2026-11-07.md'
            assert 'UTC boundary' in path.read_text(encoding='utf-8')
        finally:
            await store.close()
    asyncio.run(check())


def test_offset_episode_is_exported_by_utc_day(tmp_path):
    async def check():
        store = SQLiteMemoryStore(str(tmp_path / 'memory.db'), str(tmp_path / 'diary'))
        await store.initialize()
        try:
            await store.record_episode(Episode(summary='offset boundary', timestamp=datetime(2026, 11, 8, 0, 10, tzinfo=timezone(timedelta(hours=5)))))
            path = Path(await store.export_diary_markdown('2026-11-07'))
            text = path.read_text(encoding='utf-8')
            assert 'offset boundary' in text
            assert '[19:10]' in text
        finally:
            await store.close()
    asyncio.run(check())
