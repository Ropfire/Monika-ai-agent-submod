"""Unit tests for Smart Reminders & Promises (backend/memory/reminders.py)."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.memory.models import Fact
from backend.memory.reminders import ReminderStore, reminders_router
from backend.memory.sqlite_store import SQLiteMemoryStore


def test_reminder_store_coexists_with_sqlite_memory_store(tmp_path):
    async def check():
        db_path = tmp_path / "shared.db"
        memory_store = SQLiteMemoryStore(str(db_path), str(tmp_path / "diary"))
        reminder_store = ReminderStore(db_path)

        await memory_store.initialize()
        await reminder_store.initialize()
        try:
            await memory_store.remember_fact(Fact(content="Любит зелёный чай", category="preferences"))
            rem = await reminder_store.add("Заварить чай вечером", source="chat")
            assert rem["status"] == "pending"
            assert await reminder_store.count_pending() == 1

            facts = await memory_store.list_active_facts()
            assert any("зелёный чай" in f.content for f in facts)
        finally:
            await reminder_store.close()
            await memory_store.close()

    asyncio.run(check())


def test_reminder_crud_due_filtering_and_prompt_block(tmp_path):
    async def check():
        store = ReminderStore(tmp_path / "reminders.db")
        await store.initialize()
        try:
            now = datetime(2026, 11, 24, 15, 0, tzinfo=timezone.utc)
            past_due = (now - timedelta(minutes=15)).isoformat()
            # Timezone-offset ISO timestamp equal to 14:30 UTC (also due!)
            tz_offset_due = "2026-11-24T19:30:00+05:00"
            future_due = (now + timedelta(hours=3)).isoformat()

            r_past = await store.add("Позвонить врачу", due_at=past_due, source="chat")
            r_tz = await store.add("Проверить почту", due_at=tz_offset_due, source="telegram")
            r_future = await store.add("Подготовить отчёт", due_at=future_due, source="dashboard")
            r_undated = await store.add("Прочитать книгу", due_at=None, source="chat")

            # Empty prompt block before any due time
            early_block = await store.format_due_prompt_block(now=now - timedelta(hours=2))
            assert early_block == ""

            due = await store.due_reminders(now=now)
            due_ids = [r["id"] for r in due]
            assert r_past["id"] in due_ids
            assert r_tz["id"] in due_ids
            assert r_future["id"] not in due_ids
            assert r_undated["id"] not in due_ids

            block = await store.format_due_prompt_block(now=now)
            assert "=== АКТУАЛЬНЫЕ НАПОМИНАНИЯ И ОБЕЩАНИЯ ===" in block
            assert "Позвонить врачу" in block
            assert "Проверить почту" in block
            assert "Подготовить отчёт" not in block

            # Notification tracking prevents duplicate Telegram pushes
            assert await store.mark_notified(r_past["id"], now=now) is True
            unnotified = await store.due_reminders(now=now, unnotified_only=True)
            assert [r["id"] for r in unnotified] == [r_tz["id"]]

            # Complete & list filtering
            assert await store.complete(r_past["id"]) is True
            assert await store.complete("nonexistent-id") is False
            pending = await store.list_reminders(status="pending")
            completed = await store.list_reminders(status="completed")
            all_items = await store.list_reminders(status="all")
            assert len(pending) == 3
            assert [r["id"] for r in completed] == [r_past["id"]]
            assert len(all_items) == 4

            # Delete
            assert await store.delete(r_undated["id"]) is True
            assert await store.delete(r_undated["id"]) is False
            assert await store.get(r_undated["id"]) is None
        finally:
            await store.close()

    asyncio.run(check())


def test_reminder_validation_errors(tmp_path):
    async def check():
        store = ReminderStore(tmp_path / "val.db")
        await store.initialize()
        try:
            with pytest.raises(ValueError):
                await store.add("   ")
            with pytest.raises(ValueError):
                await store.add("x" * 501)
            with pytest.raises(ValueError):
                await store.add("Позвонить", due_at="not-a-date")
            with pytest.raises(ValueError):
                await store.list_reminders(status="invalid")
        finally:
            await store.close()

    asyncio.run(check())


def test_reminders_router_endpoints(tmp_path):
    store = ReminderStore(tmp_path / "router.db")
    asyncio.run(store.initialize())
    state = {"store": store}

    app = FastAPI()
    app.include_router(reminders_router(lambda: state["store"]))

    try:
        with TestClient(app) as client:
            # Create
            resp = client.post(
                "/api/reminders",
                json={"text": "Выпить воды", "due_at": "2026-11-24T18:00:00Z", "source": "dashboard"},
            )
            assert resp.status_code == 200
            created = resp.json()["reminder"]
            rem_id = created["id"]
            assert created["text"] == "Выпить воды"

            # Invalid due_at -> 422
            bad = client.post("/api/reminders", json={"text": "Тест", "due_at": "tomorrowish"})
            assert bad.status_code == 422

            # List pending
            listed = client.get("/api/reminders?status=pending")
            assert listed.status_code == 200
            assert listed.json()["count"] == 1
            assert listed.json()["reminders"][0]["id"] == rem_id

            # Complete
            done = client.post(f"/api/reminders/{rem_id}/complete")
            assert done.status_code == 200
            assert done.json()["completed"] is True

            assert client.post("/api/reminders/missing-id/complete").status_code == 404

            # Delete
            deleted = client.delete(f"/api/reminders/{rem_id}")
            assert deleted.status_code == 200
            assert deleted.json()["deleted"] is True
            assert client.delete(f"/api/reminders/{rem_id}").status_code == 404

            # Unavailable store -> 503
            state["store"] = None
            assert client.get("/api/reminders").status_code == 503
    finally:
        asyncio.run(store.close())


def test_reminder_prefix_completion_and_empty_due_at(tmp_path):
    async def check():
        store = ReminderStore(tmp_path / "prefix.db")
        await store.initialize()
        try:
            item = await store.add("Полить цветы", due_at="", source="dashboard")
            assert item["due_at"] is None
            prefix = item["id"][:8]
            fetched = await store.get(prefix)
            assert fetched is not None and fetched["id"] == item["id"]
            assert await store.complete(prefix) is True
            after = await store.get(item["id"])
            assert after["status"] == "completed"
        finally:
            await store.close()

    asyncio.run(check())
