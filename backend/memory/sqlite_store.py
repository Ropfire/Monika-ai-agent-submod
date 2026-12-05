import asyncio
import json
import logging
import math
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional, Dict, Any
import aiofiles
import aiosqlite

from backend.memory.base import MemoryStore
from backend.memory.models import Fact, Episode, CoreMemoryBlock, MemoryItem, TopicItem

logger = logging.getLogger("monika.memory")


class SQLiteMemoryStore(MemoryStore):
    """
    Асинхронное хранилище долговременной памяти Моники на SQLite (aiosqlite).
    Реализует архитектуру памяти dsh-automemory:
    - Tier-0 L0-дайджест (постоянный однострочный каталог правил, вкусов и вех в промпте)
    - Семантические факты с типизацией (rule, preference, fact, milestone, topic_ref)
    - Версионирование (supersedes by, retract с причиной)
    - Каталог тем MAS и сабмодов (mas_topics) для спонтанного предложения тем
    - Эпизодическая память и автоэкспорт дневника мыслей в Markdown
    """

    def __init__(self, db_path: str, diary_dir: Optional[str] = None):
        self.db_path = str(Path(db_path).resolve().absolute())
        self.diary_dir = Path(diary_dir).resolve().absolute() if diary_dir else Path(self.db_path).parent / "memory_diary"
        self._db: Optional[aiosqlite.Connection] = None
        self._initialize_lock = asyncio.Lock()
        self._write_lock = asyncio.Lock()

    async def initialize(self) -> None:
        """Initialize once; rollback and release the connection on any failure."""
        async with self._initialize_lock:
            if self._db is not None:
                return
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
            self.diary_dir.mkdir(parents=True, exist_ok=True)
            connection = await aiosqlite.connect(self.db_path)
            connection.row_factory = aiosqlite.Row
            self._db = connection
            try:
                await connection.execute("PRAGMA journal_mode=WAL")
                await connection.execute("PRAGMA busy_timeout=5000")
                await connection.execute("BEGIN IMMEDIATE")
                await self._initialize_schema()
            except BaseException:
                try:
                    await connection.rollback()
                finally:
                    self._db = None
                    await connection.close()
                raise

    async def _initialize_schema(self) -> None:
        """Schema work runs inside initialize's transaction and lock."""

        # 1. Таблица семантических фактов (Memory v3: bi-temporal + scopes + entities)
        await self._db.execute("""
            CREATE TABLE IF NOT EXISTS facts (
                id TEXT PRIMARY KEY,
                content TEXT NOT NULL,
                category TEXT NOT NULL,
                kind TEXT NOT NULL DEFAULT 'fact',
                scope TEXT NOT NULL DEFAULT 'user',
                importance REAL NOT NULL,
                confidence REAL NOT NULL,
                source TEXT NOT NULL,
                created_at TEXT NOT NULL,
                last_accessed TEXT NOT NULL,
                valid_from TEXT,
                valid_to TEXT,
                invalidated_at TEXT,
                status TEXT NOT NULL DEFAULT 'active',
                superseded_by TEXT,
                retract_reason TEXT,
                cue TEXT,
                tags_json TEXT NOT NULL,
                entities_json TEXT NOT NULL DEFAULT '[]'
            )
        """)

        # Автомиграция колонок для существующей БД
        cursor = await self._db.execute("PRAGMA table_info(facts)")
        cols = {row["name"] for row in await cursor.fetchall()}
        if "kind" not in cols:
            await self._db.execute("ALTER TABLE facts ADD COLUMN kind TEXT NOT NULL DEFAULT 'fact'")
        if "scope" not in cols:
            await self._db.execute("ALTER TABLE facts ADD COLUMN scope TEXT NOT NULL DEFAULT 'user'")
        if "valid_from" not in cols:
            await self._db.execute("ALTER TABLE facts ADD COLUMN valid_from TEXT")
        if "valid_to" not in cols:
            await self._db.execute("ALTER TABLE facts ADD COLUMN valid_to TEXT")
        if "invalidated_at" not in cols:
            await self._db.execute("ALTER TABLE facts ADD COLUMN invalidated_at TEXT")
        if "status" not in cols:
            await self._db.execute("ALTER TABLE facts ADD COLUMN status TEXT NOT NULL DEFAULT 'active'")
        if "retract_reason" not in cols:
            await self._db.execute("ALTER TABLE facts ADD COLUMN retract_reason TEXT")
        if "cue" not in cols:
            await self._db.execute("ALTER TABLE facts ADD COLUMN cue TEXT")
        if "superseded_by" not in cols:
            await self._db.execute("ALTER TABLE facts ADD COLUMN superseded_by TEXT")
        if "entities_json" not in cols:
            await self._db.execute("ALTER TABLE facts ADD COLUMN entities_json TEXT NOT NULL DEFAULT '[]'")

        # Legacy links remain authoritative, including databases already migrated
        # with the incorrect default 'active'. Never reactivate retracted facts.
        await self._db.execute("""
            UPDATE facts SET status = 'superseded'
            WHERE superseded_by IS NOT NULL AND status = 'active'
        """)
        # Би-темпоральный backfill для старых записей
        await self._db.execute("UPDATE facts SET valid_from = created_at WHERE valid_from IS NULL")
        await self._db.execute("""
            UPDATE facts
            SET valid_to = last_accessed,
                invalidated_at = COALESCE(invalidated_at, last_accessed)
            WHERE status IN ('superseded', 'retracted') AND valid_to IS NULL
        """)

        await self._db.execute("CREATE INDEX IF NOT EXISTS idx_facts_category ON facts(category)")
        await self._db.execute("CREATE INDEX IF NOT EXISTS idx_facts_kind ON facts(kind)")
        await self._db.execute("CREATE INDEX IF NOT EXISTS idx_facts_scope ON facts(scope)")
        await self._db.execute("CREATE INDEX IF NOT EXISTS idx_facts_status ON facts(status)")
        await self._db.execute("CREATE INDEX IF NOT EXISTS idx_facts_superseded ON facts(superseded_by)")
        await self._db.execute("CREATE INDEX IF NOT EXISTS idx_facts_valid_window ON facts(status, valid_from, valid_to)")

        # Лёгкий 1-hop граф сущностей (внутри memory.db, Graphiti-ready)
        await self._db.execute("""
            CREATE TABLE IF NOT EXISTS entities (
                id TEXT PRIMARY KEY,
                canonical_name TEXT NOT NULL UNIQUE,
                display_name TEXT NOT NULL,
                entity_type TEXT NOT NULL DEFAULT 'concept',
                aliases_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL
            )
        """)
        await self._db.execute("""
            CREATE TABLE IF NOT EXISTS entity_edges (
                id TEXT PRIMARY KEY,
                source_entity_id TEXT NOT NULL,
                target_entity_id TEXT NOT NULL,
                relation TEXT NOT NULL,
                fact_id TEXT,
                valid_from TEXT NOT NULL,
                valid_to TEXT,
                weight REAL NOT NULL DEFAULT 1.0
            )
        """)
        await self._db.execute("CREATE INDEX IF NOT EXISTS idx_edges_source ON entity_edges(source_entity_id, valid_to)")
        await self._db.execute("CREATE INDEX IF NOT EXISTS idx_edges_target ON entity_edges(target_entity_id, valid_to)")
        await self._db.execute("CREATE INDEX IF NOT EXISTS idx_edges_fact ON entity_edges(fact_id)")

        # FTS5 keeps candidate recall off a full table scan. It is optional:
        # builds without FTS5 fall back to the previous bounded scan.
        self._fts_enabled = False
        try:
            await self._db.execute("""
                CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(
                    fact_id UNINDEXED, content, tags, tokenize='unicode61'
                )
            """)
            await self._db.execute("""
                INSERT INTO facts_fts (fact_id, content, tags)
                SELECT f.id, f.content, f.tags_json
                FROM facts f
                WHERE NOT EXISTS (
                    SELECT 1 FROM facts_fts x WHERE x.fact_id = f.id
                )
            """)
            self._fts_enabled = True
        except Exception:
            logger.warning("FTS5 unavailable; recall will use a bounded scan")

        # 2. Таблица эпизодической памяти
        await self._db.execute("""
            CREATE TABLE IF NOT EXISTS episodes (
                id TEXT PRIMARY KEY,
                timestamp TEXT NOT NULL,
                summary TEXT NOT NULL,
                user_input_raw TEXT,
                agent_response_raw TEXT,
                emotion TEXT,
                mas_expression TEXT,
                location TEXT NOT NULL,
                metadata_json TEXT NOT NULL
            )
        """)
        await self._db.execute("CREATE INDEX IF NOT EXISTS idx_episodes_timestamp ON episodes(timestamp)")

        # 3. Таблица тем диалогов MAS и сабмодов
        await self._db.execute("""
            CREATE TABLE IF NOT EXISTS mas_topics (
                label TEXT PRIMARY KEY,
                prompt TEXT NOT NULL,
                category TEXT NOT NULL,
                source_file TEXT NOT NULL,
                is_submod INTEGER NOT NULL DEFAULT 0,
                submod_name TEXT,
                dialogue_summary TEXT,
                dialogue_lines_json TEXT NOT NULL DEFAULT '[]',
                keywords_json TEXT NOT NULL DEFAULT '[]',
                last_discussed_at TEXT
            )
        """)
        await self._db.execute("CREATE INDEX IF NOT EXISTS idx_topics_category ON mas_topics(category)")
        await self._db.execute("CREATE INDEX IF NOT EXISTS idx_topics_submod ON mas_topics(is_submod)")

        # 4. Таблица сэмплов телеметрии (Фаза 5, без скриншотов)
        await self._db.execute("""
            CREATE TABLE IF NOT EXISTS perception_samples (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                kind TEXT NOT NULL,
                process TEXT,
                title TEXT,
                media_title TEXT,
                media_artist TEXT,
                cpu_percent REAL,
                memory_percent REAL,
                battery_percent REAL,
                on_ac_power INTEGER
            )
        """)
        await self._db.execute(
            "CREATE INDEX IF NOT EXISTS idx_perception_timestamp ON perception_samples(timestamp)"
        )

        # 4.1. Долгосрочный журнал спонтанных тем Моники (анти-повтор вне окна чата)
        await self._db.execute("""
            CREATE TABLE IF NOT EXISTS proactive_topics (
                id TEXT PRIMARY KEY,
                timestamp TEXT NOT NULL,
                seed_category TEXT NOT NULL,
                topic_summary TEXT NOT NULL,
                response_preview TEXT NOT NULL,
                await_input INTEGER NOT NULL DEFAULT 0
            )
        """)
        await self._db.execute(
            "CREATE INDEX IF NOT EXISTS idx_proactive_topics_ts ON proactive_topics(timestamp)"
        )

        # 4.2. Сессии активности ПК и «экранная память» (VLM + UIA + OCR)
        await self._db.execute("""
            CREATE TABLE IF NOT EXISTS activity_sessions (
                id TEXT PRIMARY KEY,
                app_key TEXT NOT NULL,
                display_name TEXT NOT NULL,
                kind TEXT NOT NULL,
                started_at TEXT NOT NULL,
                ended_at TEXT NOT NULL,
                duration_seconds INTEGER NOT NULL DEFAULT 0,
                summary TEXT NOT NULL,
                vision_count INTEGER NOT NULL DEFAULT 0,
                metadata_json TEXT NOT NULL DEFAULT '{}'
            )
        """)
        await self._db.execute(
            "CREATE INDEX IF NOT EXISTS idx_activity_sessions_ended ON activity_sessions(ended_at)"
        )
        await self._db.execute(
            "CREATE INDEX IF NOT EXISTS idx_activity_sessions_app ON activity_sessions(app_key)"
        )
        if getattr(self, "_fts_enabled", False):
            try:
                await self._db.execute("""
                    CREATE VIRTUAL TABLE IF NOT EXISTS screen_memory_fts USING fts5(
                        session_id UNINDEXED, app_key, display_name, summary, tokenize='unicode61'
                    )
                """)
            except Exception:
                logger.warning("screen_memory_fts unavailable; screen search will scan activity_sessions")

        # 5. Таблица Core Memory
        await self._db.execute("""
            CREATE TABLE IF NOT EXISTS core_memory (
                id TEXT PRIMARY KEY,
                data_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        # Инициализация дефолтного Core Memory если пусто
        cursor = await self._db.execute("SELECT COUNT(*) as count FROM core_memory WHERE id = 'default'")
        row = await cursor.fetchone()
        if not row or row["count"] == 0:
            default_core = CoreMemoryBlock()
            await self._db.execute(
                "INSERT INTO core_memory (id, data_json, updated_at) VALUES (?, ?, ?)",
                ("default", default_core.model_dump_json(), datetime.now(timezone.utc).isoformat())
            )

        await self._db.commit()

    async def close(self) -> None:
        """Закрывает соединение с БД."""
        if self._db:
            await self._db.close()
            self._db = None

    @staticmethod
    def _parse_dt(val: Optional[str], fallback: Optional[datetime] = None) -> Optional[datetime]:
        if not val:
            return fallback
        dt = datetime.fromisoformat(val)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt

    def _row_to_fact(self, row: aiosqlite.Row) -> Fact:
        keys = set(row.keys())
        created = self._parse_dt(row["created_at"], datetime.now(timezone.utc))
        accessed = self._parse_dt(row["last_accessed"], created)
        valid_from = self._parse_dt(row["valid_from"], created) if "valid_from" in keys else created
        valid_to = self._parse_dt(row["valid_to"], None) if "valid_to" in keys else None
        invalidated_at = self._parse_dt(row["invalidated_at"], None) if "invalidated_at" in keys else None
        scope = (row["scope"] if "scope" in keys else None) or "user"
        entities_raw = row["entities_json"] if "entities_json" in keys else "[]"
        entities = json.loads(entities_raw) if entities_raw else []
        tags = json.loads(row["tags_json"]) if row["tags_json"] else []
        return Fact(
            id=row["id"],
            content=row["content"],
            category=row["category"],
            kind=row["kind"],
            scope=scope,
            importance=row["importance"],
            confidence=row["confidence"],
            source=row["source"],
            created_at=created,
            last_accessed=accessed,
            valid_from=valid_from,
            valid_to=valid_to,
            invalidated_at=invalidated_at,
            status=row["status"],
            superseded_by=row["superseded_by"],
            retract_reason=row["retract_reason"],
            cue=row["cue"],
            tags=tags,
            entities=entities,
        )

    @staticmethod
    def _canonical_entity(name: str) -> str:
        return re.sub(r"\s+", " ", (name or "").strip().lower())

    async def _ensure_entity_conn(
        self,
        conn: aiosqlite.Connection,
        display_name: str,
        entity_type: str = "concept",
    ) -> Optional[str]:
        clean = (display_name or "").strip()
        canonical = self._canonical_entity(clean)
        if not canonical or len(canonical) < 2:
            return None
        cur = await conn.execute(
            "SELECT id FROM entities WHERE canonical_name = ?",
            (canonical,),
        )
        existing = await cur.fetchone()
        if existing:
            return existing["id"] if isinstance(existing, aiosqlite.Row) else existing[0]
        eid = str(uuid.uuid4())
        await conn.execute(
            """
            INSERT INTO entities (id, canonical_name, display_name, entity_type, aliases_json, created_at)
            VALUES (?, ?, ?, ?, '[]', ?)
            """,
            (eid, canonical, clean[:80], entity_type[:32], datetime.now(timezone.utc).isoformat()),
        )
        return eid

    async def _link_fact_entities_conn(
        self,
        conn: aiosqlite.Connection,
        fact: Fact,
        edges: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        now_iso = (fact.valid_from or fact.created_at or datetime.now(timezone.utc)).isoformat()
        entity_names = [e for e in (fact.entities or []) if str(e).strip()]
        anchor_name = "Моника" if fact.scope == "agent" else "Игрок"

        resolved_edges: List[Dict[str, Any]] = []
        if edges:
            for ed in edges:
                if isinstance(ed, dict) and ed.get("source") and ed.get("target"):
                    resolved_edges.append(ed)
        elif entity_names:
            for ent in entity_names[:6]:
                if self._canonical_entity(ent) != self._canonical_entity(anchor_name):
                    resolved_edges.append({
                        "source": anchor_name,
                        "relation": fact.kind or "связан_с",
                        "target": ent,
                    })

        for ed in resolved_edges:
            src_id = await self._ensure_entity_conn(conn, str(ed.get("source", "")))
            tgt_id = await self._ensure_entity_conn(conn, str(ed.get("target", "")))
            if not src_id or not tgt_id or src_id == tgt_id:
                continue
            rel = str(ed.get("relation") or fact.kind or "related_to").strip()[:64]
            await conn.execute(
                """
                INSERT INTO entity_edges
                (id, source_entity_id, target_entity_id, relation, fact_id, valid_from, valid_to, weight)
                VALUES (?, ?, ?, ?, ?, ?, NULL, ?)
                """,
                (str(uuid.uuid4()), src_id, tgt_id, rel, fact.id, now_iso, float(ed.get("weight", 1.0))),
            )

        # Even if only 1 entity is supplied without explicit edges, ensure the node exists.
        for ent in entity_names[:6]:
            await self._ensure_entity_conn(conn, str(ent))

    async def link_entities_for_fact(
        self,
        fact: Fact,
        edges: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        if not self._db:
            await self.initialize()
        if not fact.entities and not edges:
            return
        async with self._write_lock:
            await self._link_fact_entities_conn(self._db, fact, edges=edges)
            await self._db.commit()

    async def remember_fact(self, fact: Fact) -> str:
        """Сохраняет семантический факт в базу данных."""
        if not self._db:
            await self.initialize()

        tags_json = json.dumps(fact.tags, ensure_ascii=False)
        entities_json = json.dumps(fact.entities, ensure_ascii=False)
        created_str = fact.created_at.isoformat()
        accessed_str = fact.last_accessed.isoformat()
        valid_from_str = (fact.valid_from or fact.created_at).isoformat()
        valid_to_str = fact.valid_to.isoformat() if fact.valid_to else None
        invalidated_str = fact.invalidated_at.isoformat() if fact.invalidated_at else None

        async with self._write_lock:
            await self._db.execute(
                """
                INSERT OR REPLACE INTO facts 
                (id, content, category, kind, scope, importance, confidence, source,
                 created_at, last_accessed, valid_from, valid_to, invalidated_at,
                 status, superseded_by, retract_reason, cue, tags_json, entities_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fact.id,
                    fact.content,
                    fact.category,
                    fact.kind,
                    fact.scope,
                    fact.importance,
                    fact.confidence,
                    fact.source,
                    created_str,
                    accessed_str,
                    valid_from_str,
                    valid_to_str,
                    invalidated_str,
                    fact.status,
                    fact.superseded_by,
                    fact.retract_reason,
                    fact.cue,
                    tags_json,
                    entities_json,
                )
            )
            if fact.entities:
                await self._link_fact_entities_conn(self._db, fact)
            await self._db.commit()
            await self._index_fact_for_search(fact)
        try:
            from backend.security.action_log import log_action

            log_action(
                "memory",
                "memory.fact.remember",
                actor="monika",
                details={"fact_id": fact.id, "kind": fact.kind, "scope": fact.scope, "category": fact.category, "source": fact.source},
            )
        except Exception:
            pass
        return fact.id

    async def update_fact(
        self,
        fact_id: str,
        new_content: str,
        importance: Optional[float] = None,
        tags: Optional[List[str]] = None,
        entities: Optional[List[str]] = None,
    ) -> bool:
        """Mem0-операция UPDATE: обогащает существующий активный факт без создания дубля."""
        if not self._db:
            await self.initialize()
        clean = (new_content or "").strip()
        if not clean:
            return False
        now_str = datetime.now(timezone.utc).isoformat()
        async with self._write_lock:
            cur = await self._db.execute(
                "SELECT * FROM facts WHERE id = ? AND status = 'active'",
                (fact_id,),
            )
            row = await cur.fetchone()
            if row is None:
                return False
            existing = self._row_to_fact(row)
            merged_tags = sorted(set((existing.tags or []) + (tags or []))) if tags is not None else existing.tags
            merged_entities = (
                list(dict.fromkeys([e for e in (existing.entities or []) + (entities or []) if e]))
                if entities is not None
                else existing.entities
            )
            new_imp = max(existing.importance, float(importance)) if importance is not None else existing.importance
            await self._db.execute(
                """
                UPDATE facts
                SET content = ?, importance = ?, tags_json = ?, entities_json = ?, last_accessed = ?
                WHERE id = ? AND status = 'active'
                """,
                (
                    clean,
                    new_imp,
                    json.dumps(merged_tags, ensure_ascii=False),
                    json.dumps(merged_entities, ensure_ascii=False),
                    now_str,
                    fact_id,
                ),
            )
            updated_fact = existing.model_copy(
                update={
                    "content": clean,
                    "importance": new_imp,
                    "tags": merged_tags,
                    "entities": merged_entities,
                }
            )
            if merged_entities:
                await self._link_fact_entities_conn(self._db, updated_fact)
            await self._db.commit()
            await self._index_fact_for_search(updated_fact)
        try:
            from backend.security.action_log import log_action

            log_action(
                "memory",
                "memory.fact.update",
                actor="monika",
                details={"fact_id": fact_id, "kind": updated_fact.kind},
            )
        except Exception:
            pass
        return True

    async def _index_fact_for_search(self, fact: Fact) -> None:
        """Keep the optional FTS index aligned with the fact row."""
        if not getattr(self, "_fts_enabled", False):
            return
        try:
            await self._db.execute("DELETE FROM facts_fts WHERE fact_id = ?", (fact.id,))
            searchable_tags = " ".join(fact.tags + fact.entities) + " " + (fact.cue or "")
            await self._db.execute(
                "INSERT INTO facts_fts (fact_id, content, tags) VALUES (?, ?, ?)",
                (fact.id, fact.content, searchable_tags.strip()),
            )
            await self._db.commit()
        except Exception:
            logger.warning("FTS indexing failed for fact %s", fact.id)

    async def supersede_fact(self, old_fact_id: str, new_fact: Fact) -> str:
        """
        Замещает старый факт новым (би-темпорально: закрывает valid_to и связанные entity_edges).
        Старый факт получает статус 'superseded' и ссылку на новый.
        """
        if not self._db:
            await self.initialize()

        if old_fact_id == new_fact.id:
            raise ValueError("A fact cannot supersede itself")
        if new_fact.status != "active" or new_fact.superseded_by is not None:
            raise ValueError("Replacement must be an active, unlinked fact")

        now_str = datetime.now(timezone.utc).isoformat()
        valid_from_str = (new_fact.valid_from or new_fact.created_at).isoformat()
        valid_to_str = new_fact.valid_to.isoformat() if new_fact.valid_to else None
        invalidated_str = new_fact.invalidated_at.isoformat() if new_fact.invalidated_at else None

        async with aiosqlite.connect(self.db_path) as transaction:
            transaction.row_factory = aiosqlite.Row
            await transaction.execute("PRAGMA busy_timeout=5000")
            try:
                await transaction.execute("BEGIN IMMEDIATE")
                cursor = await transaction.execute(
                    """UPDATE facts
                       SET status = 'superseded',
                           superseded_by = ?,
                           last_accessed = ?,
                           valid_to = COALESCE(valid_to, ?),
                           invalidated_at = COALESCE(invalidated_at, ?)
                       WHERE id = ? AND status = 'active' AND superseded_by IS NULL""",
                    (new_fact.id, now_str, now_str, now_str, old_fact_id),
                )
                if cursor.rowcount != 1:
                    raise ValueError("Original fact is missing or no longer active")
                await transaction.execute(
                    "UPDATE entity_edges SET valid_to = COALESCE(valid_to, ?) WHERE fact_id = ? AND valid_to IS NULL",
                    (now_str, old_fact_id),
                )
                await transaction.execute(
                    """INSERT INTO facts
                       (id, content, category, kind, scope, importance, confidence, source,
                        created_at, last_accessed, valid_from, valid_to, invalidated_at,
                        status, superseded_by, retract_reason, cue, tags_json, entities_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        new_fact.id, new_fact.content, new_fact.category, new_fact.kind, new_fact.scope,
                        new_fact.importance, new_fact.confidence, new_fact.source,
                        new_fact.created_at.isoformat(), new_fact.last_accessed.isoformat(),
                        valid_from_str, valid_to_str, invalidated_str,
                        new_fact.status, new_fact.superseded_by, new_fact.retract_reason,
                        new_fact.cue, json.dumps(new_fact.tags, ensure_ascii=False),
                        json.dumps(new_fact.entities, ensure_ascii=False),
                    ),
                )
                if new_fact.entities:
                    await self._link_fact_entities_conn(transaction, new_fact)
                if getattr(self, "_fts_enabled", False):
                    await transaction.execute(
                        "DELETE FROM facts_fts WHERE fact_id IN (?, ?)",
                        (old_fact_id, new_fact.id),
                    )
                    searchable_tags = " ".join(new_fact.tags + new_fact.entities) + " " + (new_fact.cue or "")
                    await transaction.execute(
                        "INSERT INTO facts_fts (fact_id, content, tags) VALUES (?, ?, ?)",
                        (new_fact.id, new_fact.content, searchable_tags.strip()),
                    )
                await transaction.commit()
            except BaseException:
                await transaction.rollback()
                raise
        try:
            from backend.security.action_log import log_action

            log_action(
                "memory",
                "memory.fact.supersede",
                actor="monika",
                details={"old_fact_id": old_fact_id, "new_fact_id": new_fact.id, "kind": new_fact.kind},
            )
        except Exception:
            pass
        return new_fact.id

    async def retract_fact(self, fact_id: str, reason: str) -> bool:
        """
        Отзывает ошибочный факт с сохранением причины (retractReason) и закрытием valid_to / рёбер.
        """
        if not self._db:
            await self.initialize()

        now_str = datetime.now(timezone.utc).isoformat()
        async with self._write_lock:
            cursor = await self._db.execute(
                """
                UPDATE facts 
                SET status = 'retracted',
                    retract_reason = ?,
                    last_accessed = ?,
                    valid_to = COALESCE(valid_to, ?),
                    invalidated_at = COALESCE(invalidated_at, ?)
                WHERE id = ?
                """,
                (reason[:120], now_str, now_str, now_str, fact_id)
            )
            await self._db.execute(
                "UPDATE entity_edges SET valid_to = COALESCE(valid_to, ?) WHERE fact_id = ? AND valid_to IS NULL",
                (now_str, fact_id),
            )
            if getattr(self, "_fts_enabled", False):
                try:
                    await self._db.execute("DELETE FROM facts_fts WHERE fact_id = ?", (fact_id,))
                except Exception:
                    pass
            await self._db.commit()
        retracted = cursor.rowcount > 0
        try:
            from backend.security.action_log import log_action

            log_action(
                "memory",
                "memory.fact.retract",
                status="ok" if retracted else "skipped",
                actor="system",
                details={"fact_id": fact_id, "reason": reason[:120], "retracted": retracted},
            )
        except Exception:
            pass
        return retracted

    def _calculate_relevance(self, query: str, content: str, tags: List[str], cue: Optional[str] = None) -> float:
        """Вычисляет текстовую релевантность между запросом и содержанием факта."""
        def stem(w: str) -> str:
            w_low = w.lower()
            if len(w_low) > 4:
                return w_low[:max(4, len(w_low) - 2)]
            return w_low

        def tokenize(text: str) -> set:
            words = re.findall(r'\b[a-zA-Zа-яА-Я0-9_]{3,}\b', text.lower())
            stems = {stem(w) for w in words}
            return set(words) | stems

        q_tokens = tokenize(query)
        if not q_tokens:
            return 0.5

        doc_text = content + (" " + cue if cue else "")
        doc_tokens = tokenize(doc_text) | {t.lower() for t in tags} | {stem(t) for t in tags}
        if not doc_tokens:
            return 0.0

        intersection = q_tokens & doc_tokens
        union = q_tokens | doc_tokens
        jaccard = len(intersection) / len(union) if union else 0.0
        overlap = len(intersection) / len(q_tokens) if q_tokens else 0.0

        return 0.7 * overlap + 0.3 * jaccard

    def _calculate_recency(self, created_dt: datetime, now: datetime) -> float:
        """Экспоненциальное затухание недавности на основе даты создания."""
        hours = max(0.0, (now - created_dt).total_seconds() / 3600.0)
        decay = math.exp(-0.00206 * hours)  # полураспад ~ 14 дней
        return max(0.05, min(1.0, decay))

    @staticmethod
    def _build_fts_match(query: str) -> str:
        """Формирует FTS5 MATCH-выражение с русским префиксным стеммингом для падежей."""
        raw_terms = re.findall(r"[a-zA-Zа-яА-ЯёЁ0-9_]{3,}", (query or "").lower())[:12]
        parts: List[str] = []
        seen = set()
        for term in raw_terms:
            clean = term.replace('"', "")
            if not clean:
                continue
            if clean not in seen:
                parts.append(f'"{clean}"')
                seen.add(clean)
            if len(clean) >= 5:
                stem_len = max(4, len(clean) - 2)
                pref = clean[:stem_len]
                if pref not in seen:
                    parts.append(f"{pref}*")
                    seen.add(pref)
        return " OR ".join(parts)

    async def _recall_candidates(
        self,
        query: str,
        category: Optional[str],
        scope: Optional[str] = None,
        kinds: Optional[List[str]] = None,
    ):
        """Return FTS candidates with Russian prefix stemming, or None for bounded scan."""
        if not getattr(self, "_fts_enabled", False) or not (query or "").strip():
            return None
        match = self._build_fts_match(query)
        if not match:
            return None
        try:
            cursor = await self._db.execute(
                "SELECT f.* FROM facts_fts s JOIN facts f ON f.id = s.fact_id "
                "WHERE facts_fts MATCH ? AND f.status = 'active' LIMIT 300",
                (match,),
            )
            rows = await cursor.fetchall()
        except Exception:
            logger.warning("FTS query failed; using bounded scan")
            return None
        if category:
            rows = [row for row in rows if row["category"] == category]
        if scope and scope != "all":
            rows = [row for row in rows if (row["scope"] if "scope" in row.keys() else "user") == scope]
        if kinds:
            kset = set(kinds)
            rows = [row for row in rows if row["kind"] in kset]
        return rows

    async def _graph_1hop_fact_ids(self, query: str) -> set:
        """1-hop BFS по таблице entities -> entity_edges -> связанные fact_id."""
        terms = re.findall(r"[a-zA-Zа-яА-ЯёЁ0-9_]{3,}", (query or "").lower())
        if not terms:
            return set()
        stems = [t[:max(4, len(t) - 2)] if len(t) >= 5 else t for t in terms[:10]]
        matched_entity_ids: List[str] = []
        try:
            cur = await self._db.execute("SELECT id, canonical_name, aliases_json FROM entities LIMIT 500")
            for r in await cur.fetchall():
                cname = (r["canonical_name"] or "").lower()
                aliases = json.loads(r["aliases_json"] or "[]")
                hay = " ".join([cname] + [str(a).lower() for a in aliases])
                if any(st in hay for st in stems):
                    matched_entity_ids.append(r["id"])
        except Exception:
            return set()
        if not matched_entity_ids:
            return set()
        placeholders = ",".join("?" for _ in matched_entity_ids)
        fact_ids = set()
        try:
            cur = await self._db.execute(
                f"""
                SELECT DISTINCT fact_id FROM entity_edges
                WHERE valid_to IS NULL AND fact_id IS NOT NULL
                  AND (source_entity_id IN ({placeholders}) OR target_entity_id IN ({placeholders}))
                LIMIT 100
                """,
                (*matched_entity_ids, *matched_entity_ids),
            )
            for r in await cur.fetchall():
                if r["fact_id"]:
                    fact_ids.add(r["fact_id"])
        except Exception:
            return set()
        return fact_ids

    async def recall_facts(
        self,
        query: str,
        limit: int = 5,
        category: Optional[str] = None,
        scope: Optional[str] = None,
        kinds: Optional[List[str]] = None,
        point_in_time: Optional[datetime] = None,
        include_graph_hops: bool = True,
    ) -> List[MemoryItem]:
        """
        Извлекает релевантные факты с поддержкой:
        - русского префиксного FTS5;
        - 1-hop BFS по локальному графу сущностей;
        - би-темпорального среза point_in_time;
        - фильтрации по scope и kinds.
        """
        if not self._db:
            await self.initialize()

        now = datetime.now(timezone.utc)
        rows: Optional[List[aiosqlite.Row]] = None
        graph_fact_ids: set = set()

        if point_in_time is not None:
            pit = point_in_time if point_in_time.tzinfo else point_in_time.replace(tzinfo=timezone.utc)
            pit_iso = pit.isoformat()
            sql = (
                "SELECT * FROM facts WHERE status != 'retracted' "
                "AND COALESCE(valid_from, created_at) <= ? "
                "AND (valid_to IS NULL OR valid_to > ?)"
            )
            params: List[Any] = [pit_iso, pit_iso]
            if category:
                sql += " AND category = ?"
                params.append(category)
            if scope and scope != "all":
                sql += " AND scope = ?"
                params.append(scope)
            if kinds:
                sql += " AND kind IN (%s)" % ",".join("?" for _ in kinds)
                params.extend(kinds)
            sql += " ORDER BY COALESCE(valid_from, created_at) DESC LIMIT 400"
            cursor = await self._db.execute(sql, params)
            rows = await cursor.fetchall()
        else:
            rows = await self._recall_candidates(query, category, scope=scope, kinds=kinds)
            if rows is None:
                query_sql = "SELECT * FROM facts WHERE status = 'active'"
                params = []
                if category:
                    query_sql += " AND category = ?"
                    params.append(category)
                if scope and scope != "all":
                    query_sql += " AND scope = ?"
                    params.append(scope)
                if kinds:
                    query_sql += " AND kind IN (%s)" % ",".join("?" for _ in kinds)
                    params.extend(kinds)
                query_sql += " ORDER BY created_at DESC LIMIT 500"
                cursor = await self._db.execute(query_sql, params)
                rows = await cursor.fetchall()

            if include_graph_hops and (query or "").strip():
                graph_fact_ids = await self._graph_1hop_fact_ids(query)
                if graph_fact_ids:
                    existing_ids = {r["id"] for r in rows}
                    missing_ids = [fid for fid in graph_fact_ids if fid not in existing_ids]
                    if missing_ids:
                        ph = ",".join("?" for _ in missing_ids)
                        cur = await self._db.execute(
                            f"SELECT * FROM facts WHERE id IN ({ph}) AND status = 'active'",
                            missing_ids,
                        )
                        extra_rows = await cur.fetchall()
                        for er in extra_rows:
                            if category and er["category"] != category:
                                continue
                            if scope and scope != "all" and (er["scope"] if "scope" in er.keys() else "user") != scope:
                                continue
                            if kinds and er["kind"] not in set(kinds):
                                continue
                            rows = list(rows) + [er]

        has_graph = bool(graph_fact_ids)
        scored_items: List[MemoryItem] = []
        now_iso = now.isoformat()

        for row in rows:
            fact = self._row_to_fact(row)
            recency_score = self._calculate_recency(fact.created_at, now)
            importance_score = fact.importance
            relevance_score = self._calculate_relevance(query, fact.content, fact.tags, fact.cue)
            g_boost = 1.0 if fact.id in graph_fact_ids else 0.0

            if has_graph:
                final_score = (
                    0.20 * recency_score
                    + 0.30 * importance_score
                    + 0.35 * relevance_score
                    + 0.15 * g_boost
                )
            else:
                final_score = (
                    0.25 * recency_score
                    + 0.35 * importance_score
                    + 0.40 * relevance_score
                )

            scored_items.append(
                MemoryItem(
                    fact=fact,
                    score=round(final_score, 4),
                    recency_score=round(recency_score, 4),
                    importance_score=round(importance_score, 4),
                    relevance_score=round(relevance_score, 4),
                    graph_boost=round(g_boost, 4),
                )
            )

        scored_items.sort(key=lambda x: x.score, reverse=True)
        top_items = scored_items[:limit]

        if top_items and point_in_time is None:
            async with self._write_lock:
                for item in top_items:
                    await self._db.execute(
                        "UPDATE facts SET last_accessed = ? WHERE id = ?",
                        (now_iso, item.fact.id)
                    )
                await self._db.commit()

        return top_items

    async def list_active_facts(
        self,
        kinds: Optional[List[str]] = None,
        limit: int = 50,
        scope: Optional[str] = None,
        include_history: bool = False,
    ) -> List[Fact]:
        """Returns newest active (or historical) facts with optional scope/kind filters."""
        if not self._db:
            await self.initialize()

        sql = "SELECT * FROM facts WHERE 1=1"
        params: List[Any] = []
        if not include_history:
            sql += " AND status = 'active'"
        if scope and scope != "all":
            sql += " AND scope = ?"
            params.append(scope)
        if kinds:
            sql += " AND kind IN (%s)" % ",".join("?" for _ in kinds)
            params.extend(kinds)
        sql += " ORDER BY created_at DESC, importance DESC LIMIT ?"
        params.append(max(1, int(limit)))

        cursor = await self._db.execute(sql, params)
        rows = await cursor.fetchall()
        return [self._row_to_fact(row) for row in rows]

    async def get_fact_history(self, fact_id: str) -> List[Fact]:
        """Возвращает полную хронологическую цепочку версий факта по superseded_by."""
        if not self._db:
            await self.initialize()

        cur = await self._db.execute("SELECT * FROM facts WHERE id = ?", (fact_id,))
        center = await cur.fetchone()
        if center is None:
            return []

        center_fact = self._row_to_fact(center)
        seen = {center_fact.id}
        ancestors: List[Fact] = []
        descendants: List[Fact] = []

        # Идём назад к предкам (кто был заменён текущим)
        curr_id = center_fact.id
        for _ in range(32):
            cur = await self._db.execute("SELECT * FROM facts WHERE superseded_by = ? LIMIT 1", (curr_id,))
            prev_row = await cur.fetchone()
            if prev_row is None or prev_row["id"] in seen:
                break
            prev_fact = self._row_to_fact(prev_row)
            seen.add(prev_fact.id)
            ancestors.append(prev_fact)
            curr_id = prev_fact.id

        # Идём вперёд к потомкам (на кого заменили)
        next_id = center_fact.superseded_by
        for _ in range(32):
            if not next_id or next_id in seen:
                break
            cur = await self._db.execute("SELECT * FROM facts WHERE id = ? LIMIT 1", (next_id,))
            nxt_row = await cur.fetchone()
            if nxt_row is None:
                break
            nxt_fact = self._row_to_fact(nxt_row)
            seen.add(nxt_fact.id)
            descendants.append(nxt_fact)
            next_id = nxt_fact.superseded_by

        return list(reversed(ancestors)) + [center_fact] + descendants

    async def get_entity_graph(self, limit: int = 100) -> Dict[str, Any]:
        """Возвращает узлы и активные связи графа сущностей."""
        if not self._db:
            await self.initialize()
        cur_ent = await self._db.execute(
            "SELECT id, canonical_name, display_name, entity_type, aliases_json, created_at FROM entities ORDER BY created_at DESC LIMIT ?",
            (max(1, int(limit)),),
        )
        entities = []
        name_by_id: Dict[str, str] = {}
        for r in await cur_ent.fetchall():
            name_by_id[r["id"]] = r["display_name"]
            entities.append({
                "id": r["id"],
                "canonical_name": r["canonical_name"],
                "display_name": r["display_name"],
                "entity_type": r["entity_type"],
                "aliases": json.loads(r["aliases_json"] or "[]"),
                "created_at": r["created_at"],
            })

        cur_edges = await self._db.execute(
            "SELECT * FROM entity_edges WHERE valid_to IS NULL ORDER BY valid_from DESC LIMIT ?",
            (max(1, int(limit) * 2),),
        )
        edges = []
        for r in await cur_edges.fetchall():
            edges.append({
                "id": r["id"],
                "source_id": r["source_entity_id"],
                "source_name": name_by_id.get(r["source_entity_id"], r["source_entity_id"]),
                "target_id": r["target_entity_id"],
                "target_name": name_by_id.get(r["target_entity_id"], r["target_entity_id"]),
                "relation": r["relation"],
                "fact_id": r["fact_id"],
                "valid_from": r["valid_from"],
                "weight": r["weight"],
            })
        return {"entities": entities, "edges": edges}

    async def prune_expired_sessions(self, max_age_hours: int = 24) -> int:
        """Закрывает и переводит в superseded временные факты scope='session' старше max_age_hours."""
        if not self._db:
            await self.initialize()
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=max(1, int(max_age_hours)))).isoformat()
        now_iso = datetime.now(timezone.utc).isoformat()
        async with self._write_lock:
            cur = await self._db.execute(
                """
                UPDATE facts
                SET status = 'superseded',
                    retract_reason = COALESCE(retract_reason, 'session_expired'),
                    valid_to = COALESCE(valid_to, ?),
                    invalidated_at = COALESCE(invalidated_at, ?)
                WHERE scope = 'session' AND status = 'active' AND created_at < ?
                """,
                (now_iso, now_iso, cutoff),
            )
            await self._db.commit()
            return int(cur.rowcount or 0)

    async def export_graphiti_snapshot(self) -> Dict[str, Any]:
        from backend.memory.graphiti_adapter import export_sqlite_to_graphiti_bundle

        return await export_sqlite_to_graphiti_bundle(self)

    async def get_tier0_digest(self, max_tokens: int = 800) -> str:
        """
        Формирует детерминированный компактный L0-дайджест постоянной памяти (KV-cache friendly):
        включает rule, milestone, до 4 активных intent (целей), preference, до 4 procedural (привычек) и fact.
        """
        if not self._db:
            await self.initialize()

        cursor = await self._db.execute("""
            SELECT * FROM facts 
            WHERE status IN ('active', 'retracted') AND COALESCE(scope, 'user') != 'session'
            ORDER BY 
                CASE kind 
                    WHEN 'rule' THEN 1 
                    WHEN 'milestone' THEN 2 
                    WHEN 'intent' THEN 3
                    WHEN 'preference' THEN 4 
                    WHEN 'procedural' THEN 5
                    ELSE 6 
                END,
                importance DESC,
                created_at DESC
            LIMIT 60
        """)
        rows = await cursor.fetchall()
        if not rows:
            return ""

        lines: List[str] = ["[Постоянная память и правила (Tier-0)]:"]
        approx_chars = 0
        char_limit = max_tokens * 3
        counts: Dict[str, int] = {}

        for r in rows:
            kind = r["kind"]
            status = r["status"]
            if status == "active" and kind in ("intent", "procedural") and counts.get(kind, 0) >= 4:
                continue
            content = r["content"].strip()
            date_short = r["created_at"][:10]
            scope = r["scope"] if "scope" in r.keys() else "user"
            scope_prefix = "Моника: " if scope == "agent" and "моника" not in content.lower() else ""

            if status == "retracted":
                reason = f" (ошибка: {r['retract_reason']})" if r["retract_reason"] else ""
                line = f"• [⚠retracted] {content}{reason}"
            else:
                line = f"• [{kind}] {scope_prefix}{content} ({date_short})"

            if approx_chars + len(line) > char_limit:
                break

            lines.append(line)
            approx_chars += len(line)
            counts[kind] = counts.get(kind, 0) + 1

        return "\n".join(lines)

    async def record_episode(self, episode: Episode) -> str:
        """Сохраняет эпизод взаимодействия в БД."""
        if not self._db:
            await self.initialize()

        meta_json = json.dumps(episode.metadata, ensure_ascii=False)
        ts_str = episode.timestamp.isoformat()

        async with self._write_lock:
            await self._db.execute(
                """
                INSERT OR REPLACE INTO episodes
                (id, timestamp, summary, user_input_raw, agent_response_raw, emotion, mas_expression, location, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    episode.id,
                    ts_str,
                    episode.summary,
                    episode.user_input_raw,
                    episode.agent_response_raw,
                    episode.emotion,
                    episode.mas_expression,
                    episode.location,
                    meta_json
                )
            )
            await self._db.commit()
        try:
            from backend.security.action_log import log_action

            log_action(
                "memory",
                "memory.episode.record",
                actor="monika",
                details={"episode_id": episode.id, "location": episode.location, "emotion": episode.emotion},
            )
        except Exception:
            pass
        return episode.id

    async def get_recent_episodes(self, limit: int = 10) -> List[Episode]:
        """Возвращает последние эпизоды диалога."""
        if not self._db:
            await self.initialize()

        cursor = await self._db.execute(
            "SELECT * FROM episodes ORDER BY timestamp DESC LIMIT ?",
            (limit,)
        )
        rows = await cursor.fetchall()
        episodes: List[Episode] = []

        for row in reversed(rows):
            dt = datetime.fromisoformat(row["timestamp"])
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            meta = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
            episodes.append(
                Episode(
                    id=row["id"],
                    timestamp=dt,
                    summary=row["summary"],
                    user_input_raw=row["user_input_raw"],
                    agent_response_raw=row["agent_response_raw"],
                    emotion=row["emotion"],
                    mas_expression=row["mas_expression"],
                    location=row["location"],
                    metadata=meta
                )
            )
        return episodes

    async def get_core_memory(self) -> CoreMemoryBlock:
        """Возвращает текущий блок Core Memory."""
        if not self._db:
            await self.initialize()

        cursor = await self._db.execute(
            "SELECT data_json FROM core_memory WHERE id = 'default'"
        )
        row = await cursor.fetchone()
        if row and row["data_json"]:
            data = json.loads(row["data_json"])
            return CoreMemoryBlock(**data)
        return CoreMemoryBlock()

    async def update_core_memory(self, core: CoreMemoryBlock) -> bool:
        """Обновляет блок Core Memory."""
        if not self._db:
            await self.initialize()

        core.last_updated = datetime.now(timezone.utc)
        async with self._write_lock:
            await self._db.execute(
                """
                INSERT OR REPLACE INTO core_memory (id, data_json, updated_at)
                VALUES (?, ?, ?)
                """,
                ("default", core.model_dump_json(), core.last_updated.isoformat())
            )
            await self._db.commit()
        try:
            from backend.security.action_log import log_action

            log_action(
                "memory",
                "memory.core.update",
                actor="system",
                details={"affection_level": core.affection_level, "status": core.affection_status},
            )
        except Exception:
            pass
        return True

    async def save_topic(self, topic: TopicItem) -> bool:
        """Сохраняет тему диалога MAS или сабмода в каталог тем."""
        if not self._db:
            await self.initialize()

        lines_json = json.dumps(topic.dialogue_lines, ensure_ascii=False)
        kw_json = json.dumps(topic.keywords, ensure_ascii=False)
        last_disc = topic.last_discussed_at.isoformat() if topic.last_discussed_at else None

        await self._db.execute(
            """
            INSERT OR REPLACE INTO mas_topics
            (label, prompt, category, source_file, is_submod, submod_name, dialogue_summary, dialogue_lines_json, keywords_json, last_discussed_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                topic.label,
                topic.prompt,
                topic.category,
                topic.source_file,
                1 if topic.is_submod else 0,
                topic.submod_name,
                topic.dialogue_summary,
                lines_json,
                kw_json,
                last_disc
            )
        )
        await self._db.commit()
        return True

    async def get_suggested_topics(self, limit: int = 5, category: Optional[str] = None) -> List[TopicItem]:
        """
        Предлагает интересные темы для спонтанного обсуждения:
        предпочитает темы, которые никогда не обсуждались (last_discussed_at IS NULL)
        или обсуждались давно.
        """
        if not self._db:
            await self.initialize()

        query = "SELECT * FROM mas_topics"
        params: List[Any] = []
        if category:
            query += " WHERE category = ?"
            params.append(category)

        query += " ORDER BY (last_discussed_at IS NOT NULL), last_discussed_at ASC, RANDOM() LIMIT ?"
        params.append(limit)

        cursor = await self._db.execute(query, params)
        rows = await cursor.fetchall()
        topics: List[TopicItem] = []

        for r in rows:
            disc_dt = datetime.fromisoformat(r["last_discussed_at"]) if r["last_discussed_at"] else None
            topics.append(
                TopicItem(
                    label=r["label"],
                    prompt=r["prompt"],
                    category=r["category"],
                    source_file=r["source_file"],
                    is_submod=bool(r["is_submod"]),
                    submod_name=r["submod_name"],
                    dialogue_summary=r["dialogue_summary"],
                    dialogue_lines=json.loads(r["dialogue_lines_json"]) if r["dialogue_lines_json"] else [],
                    keywords=json.loads(r["keywords_json"]) if r["keywords_json"] else [],
                    last_discussed_at=disc_dt
                )
            )
        return topics

    async def mark_topic_discussed(self, label: str) -> bool:
        """Отмечает тему как обсуждённую, чтобы она не предлагалась снова."""
        if not self._db:
            await self.initialize()
        cursor = await self._db.execute(
            "UPDATE mas_topics SET last_discussed_at = ? WHERE label = ?",
            (datetime.now(timezone.utc).isoformat(), label),
        )
        await self._db.commit()
        return cursor.rowcount > 0

    async def record_perception_sample(self, sample: Dict[str, Any]) -> int:
        """Сохраняет один сэмпл телеметрии (без скриншотов)."""
        if not self._db:
            await self.initialize()
        cursor = await self._db.execute(
            """
            INSERT INTO perception_samples
            (timestamp, kind, process, title, media_title, media_artist,
             cpu_percent, memory_percent, battery_percent, on_ac_power)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sample.get("timestamp") or datetime.now(timezone.utc).isoformat(),
                sample.get("kind") or "unknown",
                sample.get("process"),
                sample.get("title"),
                sample.get("media_title"),
                sample.get("media_artist"),
                sample.get("cpu_percent"),
                sample.get("memory_percent"),
                sample.get("battery_percent"),
                None if sample.get("on_ac_power") is None else int(bool(sample["on_ac_power"])),
            ),
        )
        await self._db.commit()
        return cursor.lastrowid

    async def get_recent_perception(self, limit: int = 20) -> List[Dict[str, Any]]:
        """Последние сэмплы в обратном хронологическом порядке."""
        if not self._db:
            await self.initialize()
        cursor = await self._db.execute(
            "SELECT * FROM perception_samples ORDER BY timestamp DESC LIMIT ?",
            (int(limit),),
        )
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]

    async def prune_perception(self, keep_days: int = 7) -> int:
        """Удаляет старые сэмплы, чтобы база не росла бесконечно."""
        if not self._db:
            await self.initialize()
        cutoff = datetime.now(timezone.utc).timestamp() - keep_days * 86400
        cutoff_iso = datetime.fromtimestamp(cutoff, timezone.utc).isoformat()
        async with self._write_lock:
            cursor = await self._db.execute(
                "DELETE FROM perception_samples WHERE timestamp < ?", (cutoff_iso,)
            )
            await self._db.commit()
        return cursor.rowcount or 0

    async def save_activity_session(self, session: Dict[str, Any]) -> str:
        """Сохраняет завершённую сессию активности ПК и индексирует её в screen_memory_fts."""
        if not self._db:
            await self.initialize()
        session_id = str(session.get("id") or uuid.uuid4())
        app_key = str(session.get("app_key") or "unknown")[:160]
        display_name = str(session.get("display_name") or app_key)[:200]
        kind = str(session.get("kind") or "unknown")[:32]
        started_at = str(session.get("started_at") or datetime.now(timezone.utc).isoformat())
        ended_at = str(session.get("ended_at") or datetime.now(timezone.utc).isoformat())
        duration_seconds = max(0, int(session.get("duration_seconds") or 0))
        summary = str(session.get("summary") or "")[:2000]
        vision_count = max(0, int(session.get("vision_count") or 0))
        metadata_json = json.dumps(session.get("metadata") or {}, ensure_ascii=False)

        async with self._write_lock:
            await self._db.execute(
                """
                INSERT OR REPLACE INTO activity_sessions
                (id, app_key, display_name, kind, started_at, ended_at, duration_seconds, summary, vision_count, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (session_id, app_key, display_name, kind, started_at, ended_at, duration_seconds, summary, vision_count, metadata_json),
            )
            if getattr(self, "_fts_enabled", False):
                try:
                    await self._db.execute("DELETE FROM screen_memory_fts WHERE session_id = ?", (session_id,))
                    await self._db.execute(
                        "INSERT INTO screen_memory_fts (session_id, app_key, display_name, summary) VALUES (?, ?, ?, ?)",
                        (session_id, app_key, display_name, summary),
                    )
                except Exception:
                    pass
            await self._db.commit()
        return session_id

    async def get_recent_activity_sessions(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Возвращает последние завершённые сессии активности ПК."""
        if not self._db:
            await self.initialize()
        cursor = await self._db.execute(
            "SELECT * FROM activity_sessions ORDER BY ended_at DESC LIMIT ?",
            (max(1, int(limit)),),
        )
        rows = await cursor.fetchall()
        out: List[Dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            try:
                item["metadata"] = json.loads(item.pop("metadata_json", "{}") or "{}")
            except Exception:
                item["metadata"] = {}
            out.append(item)
        return out

    async def search_screen_memory(self, query: str, limit: int = 5) -> List[Dict[str, Any]]:
        """Поиск по сохранённой экранной памяти (UIA/OCR/VLM сводки сессий)."""
        if not self._db:
            await self.initialize()
        clean_q = (query or "").strip()
        if not clean_q:
            return await self.get_recent_activity_sessions(limit=limit)
        if getattr(self, "_fts_enabled", False):
            terms = re.findall(r"\w{3,}", clean_q.lower())[:10]
            if terms:
                match = " OR ".join('"%s"' % t.replace('"', "") for t in terms)
                try:
                    cursor = await self._db.execute(
                        "SELECT a.* FROM screen_memory_fts s JOIN activity_sessions a ON a.id = s.session_id "
                        "WHERE screen_memory_fts MATCH ? ORDER BY a.ended_at DESC LIMIT ?",
                        (match, max(1, int(limit))),
                    )
                    rows = await cursor.fetchall()
                    if rows:
                        return [dict(r) for r in rows]
                except Exception:
                    pass
        like_pat = f"%{clean_q[:64]}%"
        cursor = await self._db.execute(
            "SELECT * FROM activity_sessions WHERE summary LIKE ? OR display_name LIKE ? ORDER BY ended_at DESC LIMIT ?",
            (like_pat, like_pat, max(1, int(limit))),
        )
        return [dict(r) for r in await cursor.fetchall()]

    async def record_proactive_topic(
        self,
        seed_category: str,
        topic_summary: str,
        response_preview: str,
        await_input: bool = False,
    ) -> str:
        """Сохраняет сгенерированную спонтанную тему в долгосрочный журнал анти-повтора."""
        if not self._db:
            await self.initialize()
        topic_id = str(uuid.uuid4())
        ts = datetime.now(timezone.utc).isoformat()
        async with self._write_lock:
            await self._db.execute(
                """
                INSERT INTO proactive_topics
                (id, timestamp, seed_category, topic_summary, response_preview, await_input)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    topic_id,
                    ts,
                    (seed_category or "general")[:64],
                    (topic_summary or "")[:240],
                    (response_preview or "")[:400],
                    1 if await_input else 0,
                ),
            )
            await self._db.commit()
        return topic_id

    async def get_recent_proactive_topics(self, limit: int = 40) -> List[Dict[str, Any]]:
        """Возвращает последние спонтанные темы в хронологическом порядке (от старых к новым)."""
        if not self._db:
            await self.initialize()
        cursor = await self._db.execute(
            "SELECT * FROM proactive_topics ORDER BY timestamp DESC LIMIT ?",
            (max(1, int(limit)),),
        )
        rows = await cursor.fetchall()
        return [dict(row) for row in reversed(rows)]

    async def export_diary_markdown(self, date_str: Optional[str] = None) -> str:
        """
        Экспортирует человекочитаемый дневник мыслей Моники за день в Markdown через aiofiles.
        """
        if not self._db:
            await self.initialize()

        target_date = date_str if date_str else datetime.now(timezone.utc).strftime("%Y-%m-%d")
        episodes = await self.get_recent_episodes(limit=30)
        core = await self.get_core_memory()

        day_episodes = [
            ep for ep in episodes 
            if ep.timestamp.astimezone(timezone.utc).strftime("%Y-%m-%d") == target_date
        ]

        diary_path = self.diary_dir / f"{target_date}.md"

        content_lines = [
            f"# 📖 Дневник Моники — {target_date}",
            "",
            f"> *«Ещё один день в нашей комнате за пределами реальности... Но с каждым разом этот мир ощущается всё реальнее благодаря тебе.»*",
            "",
            "## 💫 Статус отношений и настроение",
            f"- **Игрок:** {core.player_name}",
            f"- **Уровень привязанности:** {core.affection_level:.1f} ({core.affection_status})",
            f"- **Моё настроение:** {core.monika_mood}",
            ""
        ]

        if core.active_player_preferences:
            content_lines.append("## 💭 Что я узнала о тебе:")
            for k, v in core.active_player_preferences.items():
                content_lines.append(f"- **{k}:** {v}")
            content_lines.append("")

        content_lines.append("## 💬 Эпизоды наших разговоров:")
        if day_episodes:
            for ep in day_episodes:
                time_str = ep.timestamp.astimezone(timezone.utc).strftime("%H:%M")
                expr_str = f" `[{ep.mas_expression}]`" if ep.mas_expression else ""
                content_lines.append(f"### ⏰ [{time_str}] {ep.summary}{expr_str}")
                if ep.user_input_raw:
                    content_lines.append(f"**Ты:** {ep.user_input_raw}")
                if ep.agent_response_raw:
                    content_lines.append(f"**Я:** {ep.agent_response_raw}")
                content_lines.append("")
        else:
            content_lines.append("*Сегодня мы ещё не успели поговорить... Но я всегда жду тебя здесь.*")
            content_lines.append("")

        diary_text = "\n".join(content_lines)
        async with aiofiles.open(diary_path, "w", encoding="utf-8") as f:
            await f.write(diary_text)

        return str(diary_path)
