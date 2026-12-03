import asyncio
import json
import logging
import math
import re
import uuid
from datetime import datetime, timezone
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

        # 1. Таблица семантических фактов (Memory v2)
        await self._db.execute("""
            CREATE TABLE IF NOT EXISTS facts (
                id TEXT PRIMARY KEY,
                content TEXT NOT NULL,
                category TEXT NOT NULL,
                kind TEXT NOT NULL DEFAULT 'fact',
                importance REAL NOT NULL,
                confidence REAL NOT NULL,
                source TEXT NOT NULL,
                created_at TEXT NOT NULL,
                last_accessed TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                superseded_by TEXT,
                retract_reason TEXT,
                cue TEXT,
                tags_json TEXT NOT NULL
            )
        """)

        # Автомиграция колонок для существующей БД
        cursor = await self._db.execute("PRAGMA table_info(facts)")
        cols = {row["name"] for row in await cursor.fetchall()}
        if "kind" not in cols:
            await self._db.execute("ALTER TABLE facts ADD COLUMN kind TEXT NOT NULL DEFAULT 'fact'")
        if "status" not in cols:
            await self._db.execute("ALTER TABLE facts ADD COLUMN status TEXT NOT NULL DEFAULT 'active'")
        if "retract_reason" not in cols:
            await self._db.execute("ALTER TABLE facts ADD COLUMN retract_reason TEXT")
        if "cue" not in cols:
            await self._db.execute("ALTER TABLE facts ADD COLUMN cue TEXT")
        if "superseded_by" not in cols:
            await self._db.execute("ALTER TABLE facts ADD COLUMN superseded_by TEXT")

        # Legacy links remain authoritative, including databases already migrated
        # with the incorrect default 'active'. Never reactivate retracted facts.
        await self._db.execute("""
            UPDATE facts SET status = 'superseded'
            WHERE superseded_by IS NOT NULL AND status = 'active'
        """)

        await self._db.execute("CREATE INDEX IF NOT EXISTS idx_facts_category ON facts(category)")
        await self._db.execute("CREATE INDEX IF NOT EXISTS idx_facts_kind ON facts(kind)")
        await self._db.execute("CREATE INDEX IF NOT EXISTS idx_facts_status ON facts(status)")
        await self._db.execute("CREATE INDEX IF NOT EXISTS idx_facts_superseded ON facts(superseded_by)")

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

    async def remember_fact(self, fact: Fact) -> str:
        """Сохраняет семантический факт в базу данных."""
        if not self._db:
            await self.initialize()

        tags_json = json.dumps(fact.tags, ensure_ascii=False)
        created_str = fact.created_at.isoformat()
        accessed_str = fact.last_accessed.isoformat()

        async with self._write_lock:
            await self._db.execute(
                """
                INSERT OR REPLACE INTO facts 
                (id, content, category, kind, importance, confidence, source, created_at, last_accessed, status, superseded_by, retract_reason, cue, tags_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fact.id,
                    fact.content,
                    fact.category,
                    fact.kind,
                    fact.importance,
                    fact.confidence,
                    fact.source,
                    created_str,
                    accessed_str,
                    fact.status,
                    fact.superseded_by,
                    fact.retract_reason,
                    fact.cue,
                    tags_json
                )
            )
            await self._db.commit()
            await self._index_fact_for_search(fact)
        try:
            from backend.security.action_log import log_action

            log_action(
                "memory",
                "memory.fact.remember",
                actor="monika",
                details={"fact_id": fact.id, "kind": fact.kind, "category": fact.category, "source": fact.source},
            )
        except Exception:
            pass
        return fact.id

    async def _index_fact_for_search(self, fact: Fact) -> None:
        """Keep the optional FTS index aligned with the fact row."""
        if not getattr(self, "_fts_enabled", False):
            return
        try:
            await self._db.execute("DELETE FROM facts_fts WHERE fact_id = ?", (fact.id,))
            await self._db.execute(
                "INSERT INTO facts_fts (fact_id, content, tags) VALUES (?, ?, ?)",
                (fact.id, fact.content, " ".join(fact.tags) + " " + (fact.cue or "")),
            )
            await self._db.commit()
        except Exception:
            logger.warning("FTS indexing failed for fact %s", fact.id)

    async def supersede_fact(self, old_fact_id: str, new_fact: Fact) -> str:
        """
        Замещает старый факт новым (архитектура dsh-automemory).
        Старый факт получает статус 'superseded' и ссылку на новый.
        """
        if not self._db:
            await self.initialize()

        if old_fact_id == new_fact.id:
            raise ValueError("A fact cannot supersede itself")
        if new_fact.status != "active" or new_fact.superseded_by is not None:
            raise ValueError("Replacement must be an active, unlinked fact")

        # Dedicated connection prevents another coroutine's commit on self._db
        # from partially committing this operation. BEGIN IMMEDIATE serializes
        # competing replacements; the conditional UPDATE is a compare-and-swap.
        async with aiosqlite.connect(self.db_path) as transaction:
            await transaction.execute("PRAGMA busy_timeout=5000")
            try:
                await transaction.execute("BEGIN IMMEDIATE")
                cursor = await transaction.execute(
                    """UPDATE facts
                       SET status = 'superseded', superseded_by = ?, last_accessed = ?
                       WHERE id = ? AND status = 'active' AND superseded_by IS NULL""",
                    (new_fact.id, datetime.now(timezone.utc).isoformat(), old_fact_id),
                )
                if cursor.rowcount != 1:
                    raise ValueError("Original fact is missing or no longer active")
                # INSERT (not REPLACE): an existing ID must not destroy history.
                await transaction.execute(
                    """INSERT INTO facts
                       (id, content, category, kind, importance, confidence, source,
                        created_at, last_accessed, status, superseded_by,
                        retract_reason, cue, tags_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (new_fact.id, new_fact.content, new_fact.category, new_fact.kind,
                     new_fact.importance, new_fact.confidence, new_fact.source,
                     new_fact.created_at.isoformat(), new_fact.last_accessed.isoformat(),
                     new_fact.status, new_fact.superseded_by, new_fact.retract_reason,
                     new_fact.cue, json.dumps(new_fact.tags, ensure_ascii=False)),
                )
                if getattr(self, "_fts_enabled", False):
                    await transaction.execute(
                        "DELETE FROM facts_fts WHERE fact_id IN (?, ?)",
                        (old_fact_id, new_fact.id),
                    )
                    await transaction.execute(
                        "INSERT INTO facts_fts (fact_id, content, tags) VALUES (?, ?, ?)",
                        (new_fact.id, new_fact.content,
                         " ".join(new_fact.tags) + " " + (new_fact.cue or "")),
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
        Отзывает ошибочный факт с сохранением причины (retractReason).
        Факт не удаляется бесследно, а служит отрицательным уроком для модели.
        """
        if not self._db:
            await self.initialize()

        now_str = datetime.now(timezone.utc).isoformat()
        async with self._write_lock:
            cursor = await self._db.execute(
                """
                UPDATE facts 
                SET status = 'retracted', retract_reason = ?, last_accessed = ?
                WHERE id = ?
                """,
                (reason[:120], now_str, fact_id)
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

    async def _recall_candidates(self, query: str, category: Optional[str]):
        """Return FTS candidates, or None when the bounded scan should be used."""
        if not getattr(self, "_fts_enabled", False) or not (query or "").strip():
            return None
        terms = re.findall(r'\w{3,}', query.lower())[:12]
        if not terms:
            return None
        match = " OR ".join('"%s"' % term.replace('"', '') for term in terms)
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
        return rows

    async def recall_facts(
        self,
        query: str,
        limit: int = 5,
        category: Optional[str] = None
    ) -> List[MemoryItem]:
        """
        Извлекает активные факты по стэнфордскому скорингу:
        Score = w_recency * Recency + w_importance * Importance + w_relevance * Relevance
        """
        if not self._db:
            await self.initialize()

        now = datetime.now(timezone.utc)
        rows = await self._recall_candidates(query, category)
        if rows is None:
            # Bounded fallback for empty queries or builds without FTS5.
            query_sql = "SELECT * FROM facts WHERE status = 'active'"
            params: List[Any] = []
            if category:
                query_sql += " AND category = ?"
                params.append(category)
            query_sql += " ORDER BY created_at DESC LIMIT 500"
            cursor = await self._db.execute(query_sql, params)
            rows = await cursor.fetchall()

        w_recency = 0.25
        w_importance = 0.35
        w_relevance = 0.40

        scored_items: List[MemoryItem] = []
        now_iso = now.isoformat()

        for row in rows:
            created_dt = datetime.fromisoformat(row["created_at"])
            if created_dt.tzinfo is None:
                created_dt = created_dt.replace(tzinfo=timezone.utc)

            last_acc_dt = datetime.fromisoformat(row["last_accessed"])
            if last_acc_dt.tzinfo is None:
                last_acc_dt = last_acc_dt.replace(tzinfo=timezone.utc)

            tags = json.loads(row["tags_json"]) if row["tags_json"] else []

            fact = Fact(
                id=row["id"],
                content=row["content"],
                category=row["category"],
                kind=row["kind"],
                importance=row["importance"],
                confidence=row["confidence"],
                source=row["source"],
                created_at=created_dt,
                last_accessed=last_acc_dt,
                status=row["status"],
                superseded_by=row["superseded_by"],
                retract_reason=row["retract_reason"],
                cue=row["cue"],
                tags=tags
            )

            recency_score = self._calculate_recency(created_dt, now)
            importance_score = fact.importance
            relevance_score = self._calculate_relevance(query, fact.content, tags, fact.cue)

            final_score = (
                w_recency * recency_score +
                w_importance * importance_score +
                w_relevance * relevance_score
            )

            scored_items.append(
                MemoryItem(
                    fact=fact,
                    score=round(final_score, 4),
                    recency_score=round(recency_score, 4),
                    importance_score=round(importance_score, 4),
                    relevance_score=round(relevance_score, 4)
                )
            )

        scored_items.sort(key=lambda x: x.score, reverse=True)
        top_items = scored_items[:limit]

        if top_items:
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
        limit: int = 50
    ) -> List[Fact]:
        """Returns newest active facts; used to rebuild Core Memory from truth."""
        if not self._db:
            await self.initialize()

        sql = "SELECT * FROM facts WHERE status = 'active'"
        params: List[Any] = []
        if kinds:
            sql += " AND kind IN (%s)" % ",".join("?" for _ in kinds)
            params.extend(kinds)
        sql += " ORDER BY created_at DESC, importance DESC LIMIT ?"
        params.append(max(1, int(limit)))

        cursor = await self._db.execute(sql, params)
        rows = await cursor.fetchall()
        facts: List[Fact] = []
        for row in rows:
            created = datetime.fromisoformat(row["created_at"])
            accessed = datetime.fromisoformat(row["last_accessed"])
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            if accessed.tzinfo is None:
                accessed = accessed.replace(tzinfo=timezone.utc)
            facts.append(Fact(
                id=row["id"], content=row["content"], category=row["category"],
                kind=row["kind"], importance=row["importance"],
                confidence=row["confidence"], source=row["source"],
                created_at=created, last_accessed=accessed, status=row["status"],
                superseded_by=row["superseded_by"], retract_reason=row["retract_reason"],
                cue=row["cue"],
                tags=json.loads(row["tags_json"]) if row["tags_json"] else [],
            ))
        return facts

    async def get_tier0_digest(self, max_tokens: int = 800) -> str:
        """
        Формирует компактный однострочный каталог постоянной памяти (Tier-0 常驻目录)
        для системного промпта Моники в стиле dsh-automemory:
        - [rule] Жесткие правила, границы и обещания
        - [milestone] Годовщины, важные даты отношений
        - [pref] Актуальные предпочтения
        - [fact] Важные факты из жизни игрока
        - [retracted] Памятка об ошибочных выводах
        """
        if not self._db:
            await self.initialize()

        # 1. Загружаем активные факты с приоритетом: rule -> milestone -> preference -> fact
        cursor = await self._db.execute("""
            SELECT * FROM facts 
            WHERE status IN ('active', 'retracted')
            ORDER BY 
                CASE kind 
                    WHEN 'rule' THEN 1 
                    WHEN 'milestone' THEN 2 
                    WHEN 'preference' THEN 3 
                    ELSE 4 
                END,
                importance DESC,
                created_at DESC
            LIMIT 40
        """)
        rows = await cursor.fetchall()
        if not rows:
            return ""

        lines: List[str] = ["[Постоянная память и правила (Tier-0)]:"]
        approx_chars = 0
        char_limit = max_tokens * 3  # ориентировочно 1 токен ~ 3 символа кириллицы

        for r in rows:
            kind = r["kind"]
            status = r["status"]
            content = r["content"].strip()
            date_short = r["created_at"][:10]

            if status == "retracted":
                reason = f" (ошибка: {r['retract_reason']})" if r["retract_reason"] else ""
                line = f"• [⚠retracted] {content}{reason}"
            else:
                line = f"• [{kind}] {content} ({date_short})"

            if approx_chars + len(line) > char_limit:
                break

            lines.append(line)
            approx_chars += len(line)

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
