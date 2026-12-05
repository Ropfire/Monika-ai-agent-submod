"""Smart reminders and promises store backed by SQLite (aiosqlite)."""
from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Union

import aiosqlite
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

logger = logging.getLogger("monika.reminders")

_VALID_STATUSES = {"pending", "completed"}


def _parse_iso_utc(value: Optional[Union[str, datetime]]) -> Optional[datetime]:
    """Parses a datetime or ISO-8601 string and normalizes to timezone-aware UTC."""
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError as exc:
            raise ValueError(f"Некорректный формат даты/времени due_at: {value!r}") from exc
    else:
        raise ValueError("due_at должен быть строкой ISO-8601 или datetime")

    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _row_to_dict(row: aiosqlite.Row) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "text": row["text"],
        "due_at": row["due_at"],
        "status": row["status"],
        "source": row["source"],
        "created_at": row["created_at"],
        "completed_at": row["completed_at"],
        "notified_at": row["notified_at"],
    }


class ReminderStore:
    """
    SQLite-backed store for Monika's reminders and player promises.

    Shares the same `db_path` as `SQLiteMemoryStore` safely via WAL mode and
    `busy_timeout=5000`, owning only the `reminders` table.
    """

    def __init__(self, db_path: Union[str, Path]):
        self.db_path = str(Path(db_path).resolve().absolute())
        self._db: Optional[aiosqlite.Connection] = None
        self._initialize_lock = asyncio.Lock()
        self._write_lock = asyncio.Lock()

    async def initialize(self) -> None:
        """Creates the reminders table and indexes cleanly (idempotent)."""
        async with self._initialize_lock:
            if self._db is not None:
                return
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
            connection = await aiosqlite.connect(self.db_path)
            connection.row_factory = aiosqlite.Row
            self._db = connection
            try:
                await connection.execute("PRAGMA journal_mode=WAL")
                await connection.execute("PRAGMA busy_timeout=5000")
                await connection.execute("BEGIN IMMEDIATE")
                await connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS reminders (
                        id TEXT PRIMARY KEY,
                        text TEXT NOT NULL,
                        due_at TEXT,
                        status TEXT NOT NULL DEFAULT 'pending',
                        source TEXT NOT NULL DEFAULT 'chat',
                        created_at TEXT NOT NULL,
                        completed_at TEXT,
                        notified_at TEXT
                    )
                    """
                )
                await connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_reminders_status ON reminders(status)"
                )
                await connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_reminders_due_at ON reminders(due_at)"
                )
                await connection.commit()
            except BaseException:
                try:
                    await connection.rollback()
                finally:
                    self._db = None
                    await connection.close()
                raise

    async def close(self) -> None:
        """Closes the SQLite connection cleanly."""
        if self._db is not None:
            await self._db.close()
            self._db = None

    async def _ensure_db(self) -> aiosqlite.Connection:
        if self._db is None:
            await self.initialize()
        assert self._db is not None
        return self._db

    async def add(
        self,
        text: str,
        due_at: Optional[Union[str, datetime]] = None,
        source: str = "chat",
    ) -> Dict[str, Any]:
        """Creates and stores a new reminder or promise."""
        clean_text = (text or "").strip()
        if not clean_text:
            raise ValueError("Текст напоминания не может быть пустым")
        if len(clean_text) > 500:
            raise ValueError("Текст напоминания слишком длинный (максимум 500 символов)")

        due_dt = _parse_iso_utc(due_at)
        due_iso = due_dt.isoformat() if due_dt is not None else None
        clean_source = (source or "chat").strip()[:64] or "chat"
        reminder_id = str(uuid.uuid4())
        created_iso = datetime.now(timezone.utc).isoformat()

        db = await self._ensure_db()
        async with self._write_lock:
            await db.execute(
                """
                INSERT INTO reminders
                (id, text, due_at, status, source, created_at, completed_at, notified_at)
                VALUES (?, ?, ?, 'pending', ?, ?, NULL, NULL)
                """,
                (reminder_id, clean_text, due_iso, clean_source, created_iso),
            )
            await db.commit()

        try:
            from backend.security.action_log import log_action

            log_action(
                "reminder",
                "reminder.add",
                actor=clean_source,
                details={"id": reminder_id, "due_at": due_iso, "text_len": len(clean_text)},
            )
        except Exception:
            pass

        return {
            "id": reminder_id,
            "text": clean_text,
            "due_at": due_iso,
            "status": "pending",
            "source": clean_source,
            "created_at": created_iso,
            "completed_at": None,
            "notified_at": None,
        }

    async def _resolve_id(self, db: aiosqlite.Connection, reminder_id: str) -> Optional[str]:
        raw = (reminder_id or "").strip()
        if not raw:
            return None
        cursor = await db.execute("SELECT id FROM reminders WHERE id = ?", (raw,))
        row = await cursor.fetchone()
        if row:
            return row["id"]
        if len(raw) >= 8:
            cursor = await db.execute(
                "SELECT id FROM reminders WHERE id LIKE ? LIMIT 2",
                (f"{raw}%",),
            )
            matches = await cursor.fetchall()
            if len(matches) == 1:
                return matches[0]["id"]
        return None

    async def get(self, reminder_id: str) -> Optional[Dict[str, Any]]:
        """Fetches a single reminder by exact ID or unambiguous >=8-char prefix."""
        db = await self._ensure_db()
        resolved = await self._resolve_id(db, reminder_id)
        if not resolved:
            return None
        cursor = await db.execute("SELECT * FROM reminders WHERE id = ?", (resolved,))
        row = await cursor.fetchone()
        return _row_to_dict(row) if row else None

    async def list_reminders(
        self,
        status: Optional[str] = "pending",
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        """Lists reminders filtered by status ('pending', 'completed', or 'all'/None)."""
        db = await self._ensure_db()
        bounded_limit = max(1, min(int(limit), 200))

        params: List[Any] = []
        where_clause = ""
        if status and status != "all":
            if status not in _VALID_STATUSES:
                raise ValueError(f"Некорректный статус напоминаний: {status!r}")
            where_clause = "WHERE status = ?"
            params.append(status)

        query = f"""
            SELECT * FROM reminders
            {where_clause}
            ORDER BY (due_at IS NULL) ASC, due_at ASC, created_at DESC
            LIMIT ?
        """
        params.append(bounded_limit)
        cursor = await db.execute(query, params)
        rows = await cursor.fetchall()
        return [_row_to_dict(row) for row in rows]

    async def due_reminders(
        self,
        now: Optional[Union[str, datetime]] = None,
        *,
        unnotified_only: bool = False,
    ) -> List[Dict[str, Any]]:
        """Returns pending reminders whose due_at timestamp is <= now."""
        db = await self._ensure_db()
        now_dt = _parse_iso_utc(now) if now is not None else datetime.now(timezone.utc)
        assert now_dt is not None

        sql = "SELECT * FROM reminders WHERE status = 'pending' AND due_at IS NOT NULL"
        if unnotified_only:
            sql += " AND notified_at IS NULL"
        sql += " ORDER BY due_at ASC, created_at ASC"

        cursor = await db.execute(sql)
        rows = await cursor.fetchall()
        due: List[Dict[str, Any]] = []
        for row in rows:
            item = _row_to_dict(row)
            try:
                due_dt = _parse_iso_utc(item["due_at"])
            except ValueError:
                continue
            if due_dt is not None and due_dt <= now_dt:
                due.append(item)
        return due

    async def complete(self, reminder_id: str) -> bool:
        """Marks a reminder as completed (exact ID or unambiguous >=8-char prefix). Returns True if found."""
        db = await self._ensure_db()
        completed_iso = datetime.now(timezone.utc).isoformat()
        async with self._write_lock:
            resolved = await self._resolve_id(db, reminder_id)
            if not resolved:
                return False
            cursor = await db.execute(
                """
                UPDATE reminders
                SET status = 'completed', completed_at = COALESCE(completed_at, ?)
                WHERE id = ?
                """,
                (completed_iso, resolved),
            )
            await db.commit()
        ok = (cursor.rowcount or 0) > 0
        try:
            from backend.security.action_log import log_action

            log_action("reminder", "reminder.complete", status="ok" if ok else "skipped", details={"id": resolved})
        except Exception:
            pass
        return ok

    async def delete(self, reminder_id: str) -> bool:
        """Permanently deletes a reminder by ID. Returns True if found."""
        db = await self._ensure_db()
        async with self._write_lock:
            cursor = await db.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,))
            await db.commit()
        ok = (cursor.rowcount or 0) > 0
        try:
            from backend.security.action_log import log_action

            log_action("reminder", "reminder.delete", status="ok" if ok else "skipped", details={"id": reminder_id})
        except Exception:
            pass
        return ok

    async def mark_notified(
        self,
        reminder_id: str,
        now: Optional[Union[str, datetime]] = None,
    ) -> bool:
        """Marks a due reminder as externally notified (e.g. via Telegram push)."""
        db = await self._ensure_db()
        notified_dt = _parse_iso_utc(now) if now is not None else datetime.now(timezone.utc)
        assert notified_dt is not None
        async with self._write_lock:
            cursor = await db.execute(
                "UPDATE reminders SET notified_at = ? WHERE id = ?",
                (notified_dt.isoformat(), reminder_id),
            )
            await db.commit()
        return (cursor.rowcount or 0) > 0

    async def count_pending(self) -> int:
        """Returns the number of pending reminders."""
        db = await self._ensure_db()
        cursor = await db.execute("SELECT COUNT(*) AS cnt FROM reminders WHERE status = 'pending'")
        row = await cursor.fetchone()
        return int(row["cnt"]) if row else 0

    async def format_due_prompt_block(
        self,
        now: Optional[Union[str, datetime]] = None,
    ) -> str:
        """Formats currently due reminders as a compact prompt block, or '' if none are due."""
        due = await self.due_reminders(now=now)
        if not due:
            return ""

        lines = [
            "=== АКТУАЛЬНЫЕ НАПОМИНАНИЯ И ОБЕЩАНИЯ ===",
            "Подошло время мягко и естественно напомнить игроку:",
        ]
        for item in due[:8]:
            due_str = ""
            if item.get("due_at"):
                try:
                    dt = _parse_iso_utc(item["due_at"])
                    if dt is not None:
                        local_dt = dt.astimezone()
                        due_str = f" [{local_dt.strftime('%Y-%m-%d %H:%M')}]"
                except ValueError:
                    due_str = f" [{item['due_at']}]"
            lines.append(f"- {item['text']}{due_str} (id: {item['id']})")
        return "\n".join(lines)


class CreateReminderRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=500, description="Текст напоминания")
    due_at: Optional[str] = Field(default=None, description="Срок напоминания (ISO-8601)")
    source: str = Field(default="dashboard", max_length=64, description="Источник создания")


def reminders_router(store_provider: Callable[[], Optional[ReminderStore]]) -> APIRouter:
    """FastAPI router for managing Monika's reminders and promises."""
    router = APIRouter(tags=["reminders"])

    def _get_store() -> ReminderStore:
        store = store_provider()
        if store is None:
            raise HTTPException(status_code=503, detail="Reminders store unavailable")
        return store

    @router.get("/api/reminders")
    async def list_reminders_endpoint(
        status: str = Query(default="pending"),
        limit: int = Query(default=50, ge=1, le=200),
    ):
        store = _get_store()
        try:
            items = await store.list_reminders(status=status, limit=limit)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "status": "ok",
            "count": len(items),
            "reminders": items,
        }

    @router.post("/api/reminders")
    async def create_reminder_endpoint(req: CreateReminderRequest):
        store = _get_store()
        try:
            item = await store.add(text=req.text, due_at=req.due_at, source=req.source)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "status": "ok",
            "reminder": item,
        }

    @router.post("/api/reminders/{reminder_id}/complete")
    async def complete_reminder_endpoint(reminder_id: str):
        store = _get_store()
        updated = await store.complete(reminder_id)
        if not updated:
            raise HTTPException(status_code=404, detail="Reminder not found")
        return {
            "status": "ok",
            "id": reminder_id,
            "completed": True,
        }

    @router.delete("/api/reminders/{reminder_id}")
    async def delete_reminder_endpoint(reminder_id: str):
        store = _get_store()
        deleted = await store.delete(reminder_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Reminder not found")
        return {
            "status": "ok",
            "id": reminder_id,
            "deleted": True,
        }

    return router
