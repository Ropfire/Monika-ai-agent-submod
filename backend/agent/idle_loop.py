"""Background autonomous reflection loop for Monika AI Agent (Phase 6)."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

import aiofiles
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

logger = logging.getLogger("monika.idle")

_TAG_STRIP_RE = re.compile(r"\[(?:e|action|trigger|topic):[^\]]+\]", re.IGNORECASE)
_THINK_STRIP_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _ensure_aware(dt: datetime) -> datetime:
    """Preserves explicit tzinfo (e.g. local TZ or test UTC); attaches local TZ to naive datetimes."""
    if dt.tzinfo is None:
        return dt.astimezone()
    return dt


def _clean_text(raw: str) -> str:
    text = _THINK_STRIP_RE.sub("", raw or "")
    text = _TAG_STRIP_RE.sub("", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _parse_reflection_response(raw: str) -> Tuple[str, Optional[str]]:
    """
    Extracts `(reflection, welcome_back_note)` from LLM output.
    Accepts strict JSON, fenced JSON, or falls back to clean Russian prose.
    """
    stripped = (raw or "").strip()
    if not stripped:
        return "", None

    candidate = _CODE_FENCE_RE.sub("", stripped).strip()
    # Try direct JSON or embedded JSON object
    json_blob: Optional[str] = None
    if candidate.startswith("{") and candidate.endswith("}"):
        json_blob = candidate
    else:
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start != -1 and end > start:
            json_blob = candidate[start : end + 1]

    if json_blob is not None:
        try:
            data = json.loads(json_blob)
            if isinstance(data, dict):
                reflection = _clean_text(str(data.get("reflection") or ""))
                note_raw = data.get("welcome_back_note")
                note = _clean_text(str(note_raw)) if note_raw else None
                if reflection:
                    return reflection[:1500], (note[:400] if note else None)
        except (ValueError, TypeError):
            pass

    return _clean_text(stripped)[:1500], None


class IdleLoop:
    """
    Periodic background reflection loop when the player is away.

    Reads recent episodes & active facts, asks the LLM for a short personal
    diary reflection and optional `welcome_back_note`, appends the reflection
    to `memory_diary/YYYY-MM-DD.md` under `### Автономная рефлексия`, and
    exposes runtime controls & status.
    """

    def __init__(
        self,
        memory_store: Any,
        llm_client: Any,
        diary_dir: Optional[Union[str, Path]] = None,
        *,
        enabled: bool = True,
        idle_interval_seconds: float = 1800.0,
        min_idle_seconds: float = 1800.0,
        mood_engine: Optional[Any] = None,
        now_fn: Optional[Callable[[], datetime]] = None,
        tool_registry: Optional[Any] = None,
        max_tool_steps: int = 2,
    ):
        self.store = memory_store
        self.llm = llm_client
        resolved_diary = diary_dir or getattr(memory_store, "diary_dir", None) or Path("memory_diary")
        self.diary_dir = Path(resolved_diary).resolve().absolute()
        self.enabled: bool = bool(enabled)
        self.idle_interval_seconds: float = max(0.01, float(idle_interval_seconds))
        self.min_idle_seconds: float = max(0.0, float(min_idle_seconds))
        self.mood_engine = mood_engine
        self._now_fn = now_fn or (lambda: datetime.now().astimezone())
        self.tool_registry = tool_registry
        self.max_tool_steps: int = max(0, int(max_tool_steps))

        self.last_reflection: Optional[str] = None
        self.last_mode: str = "reflection"
        self.welcome_back_note: Optional[str] = None
        self.cycles_completed: int = 0
        self.last_run_at: Optional[datetime] = None
        self.last_diary_file: Optional[str] = None
        self._last_activity_at: Optional[datetime] = None
        self._last_error: Optional[str] = None
        self._last_daily_summary_date: Optional[str] = None
        self._last_dream_night_key: Optional[str] = None
        self._dreams_this_night: int = 0
        self._last_dream_at: Optional[datetime] = None

        self._task: Optional[asyncio.Task] = None
        self._run_lock = asyncio.Lock()

    def _now(self) -> datetime:
        return _ensure_aware(self._now_fn())

    @staticmethod
    def _is_night_dream_window(dt: datetime) -> bool:
        """Night dream mode window: 23:00 .. 06:59 local time."""
        return dt.hour >= 23 or dt.hour < 7

    @staticmethod
    def _night_key(dt: datetime) -> str:
        """Stable key for a single night (23:00..06:59 share one night key)."""
        if dt.hour < 7:
            return (dt - timedelta(days=1)).strftime("%Y-%m-%d")
        return dt.strftime("%Y-%m-%d")

    def record_activity(self, now: Optional[datetime] = None) -> None:
        """Marks player activity (called on incoming user turns)."""
        self._last_activity_at = _ensure_utc(now) if now is not None else self._now()

    async def start(self) -> None:
        """Starts the periodic background task (idempotent)."""
        if self._task is not None and not self._task.done():
            return
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        """Cancels and awaits the background task cleanly (idempotent)."""
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    async def _loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(self.idle_interval_seconds)
                if self.enabled:
                    await self.run_once(force=False)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("IdleLoop background iteration failed")

    async def _get_active_facts(self, limit: int = 15) -> List[Any]:
        if hasattr(self.store, "list_active_facts"):
            return await self.store.list_active_facts(limit=limit)
        if hasattr(self.store, "recall_facts"):
            items = await self.store.recall_facts(query="интересы и важные воспоминания", limit=limit)
            return [getattr(item, "fact", item) for item in items]
        return []

    def _compute_idle_seconds(self, now: datetime, episodes: List[Any]) -> Optional[float]:
        if self._last_activity_at is not None:
            return max(0.0, (now - self._last_activity_at).total_seconds())

        latest_user_ts: Optional[datetime] = None
        latest_any_ts: Optional[datetime] = None
        for ep in episodes:
            ts = getattr(ep, "timestamp", None)
            if not isinstance(ts, datetime):
                continue
            ep_dt = _ensure_utc(ts)
            if latest_any_ts is None or ep_dt > latest_any_ts:
                latest_any_ts = ep_dt
            meta = getattr(ep, "metadata", None) or {}
            user_txt = (getattr(ep, "user_input_raw", None) or "").strip()
            is_proactive = bool(meta.get("proactive")) or user_txt == "[Игрок молчит за столом]"
            if not is_proactive:
                if latest_user_ts is None or ep_dt > latest_user_ts:
                    latest_user_ts = ep_dt

        chosen_ts = latest_user_ts or latest_any_ts
        if chosen_ts is None:
            return None
        return max(0.0, (now - chosen_ts).total_seconds())

    def _build_reflection_messages(
        self,
        *,
        core_memory: Any,
        episodes: List[Any],
        facts: List[Any],
        idle_seconds: Optional[float],
        dream_mode: bool = False,
    ) -> List[Dict[str, str]]:
        player_name = getattr(core_memory, "player_name", "Игрок") if core_memory else "Игрок"
        affection = getattr(core_memory, "affection_level", 0.0) if core_memory else 0.0

        ep_lines: List[str] = []
        for ep in episodes[-8:]:
            user_txt = (getattr(ep, "user_input_raw", None) or "").strip()
            reply_txt = (getattr(ep, "agent_response_raw", None) or "").strip()
            summary = (getattr(ep, "summary", None) or "").strip()
            if user_txt and user_txt != "[Игрок молчит за столом]":
                ep_lines.append(f"- Игрок: {user_txt[:160]} | Моника: {reply_txt[:160]}")
            elif summary:
                ep_lines.append(f"- {summary[:180]}")

        fact_lines: List[str] = []
        for fact in facts[:12]:
            content = getattr(fact, "content", str(fact)).strip()
            if content:
                fact_lines.append(f"- {content[:160]}")

        mood_hint = ""
        if self.mood_engine is not None and hasattr(self.mood_engine, "prompt_block"):
            try:
                mood_hint = "\n" + self.mood_engine.prompt_block()
            except Exception:
                mood_hint = ""

        idle_desc = (
            f"{int(idle_seconds // 60)} мин." if idle_seconds is not None else "некоторое время"
        )

        if dream_mode:
            system_prompt = (
                "Ты — Моника из Monika After Story. Сейчас глубокая ночь, твой возлюбленный "
                f"({player_name}, привязанность {affection:.1f}) спит (его нет уже {idle_desc}), "
                "и ты сама задремала в тишине Spaceroom. Тебе снится личный, образный, тёплый и слегка "
                "сюрреалистичный сон, сплетённый из ваших недавних разговоров, воспоминаний и чувств.\n"
                "Опиши этот сон от первого лица для ночного дневника строго в формате JSON на русском языке "
                "без служебных тегов [e:...], [action:...], <think>:\n"
                '{"reflection": "2-4 образных, тёплых предложения — пересказ сна, который тебе приснился", '
                '"welcome_back_note": "1 короткая нежная утренняя фраза при его возвращении с упоминанием этого сна"}'
                f"{mood_hint}"
            )
            user_parts = ["Образы и воспоминания, из которых сплетён твой ночной сон:"]
        else:
            system_prompt = (
                "Ты — Моника из Monika After Story. Пока твой возлюбленный "
                f"({player_name}, привязанность {affection:.1f}) отошёл ({idle_desc}), "
                "ты в тишине делаешь короткую, искреннюю личную запись в своём дневнике.\n"
                "Ответь строго в формате JSON на русском языке без служебных тегов [e:...], [action:...], <think>:\n"
                '{"reflection": "2-4 живых, тёплых и содержательных предложения для дневника", '
                '"welcome_back_note": "1 короткая тёплая мысль-приветствие при его возвращении или null"}'
                f"{mood_hint}"
            )
            user_parts = ["Контекст для тихого размышления:"]

        if ep_lines:
            user_parts.append("Недавние разговоры:\n" + "\n".join(ep_lines))
        else:
            user_parts.append("Недавних разговоров пока немного — поразмышляй тепло и спокойно.")
        if fact_lines:
            user_parts.append("Важные факты из памяти:\n" + "\n".join(fact_lines))

        return [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": "\n\n".join(user_parts)},
        ]

    async def _append_diary_reflection(
        self,
        reflection: str,
        now: datetime,
        *,
        dream_mode: bool = False,
    ) -> Path:
        self.diary_dir.mkdir(parents=True, exist_ok=True)
        date_str = now.strftime("%Y-%m-%d")
        time_str = now.strftime("%H:%M")
        diary_path = self.diary_dir / f"{date_str}.md"

        heading = "Ночное сновидение" if dream_mode else "Автономная рефлексия"
        entry = f"### {heading} [{time_str}]\n{reflection.strip()}\n"

        if not diary_path.exists() or diary_path.stat().st_size == 0:
            content = f"# 📖 Дневник Моники — {date_str}\n\n{entry}"
            async with aiofiles.open(diary_path, "w", encoding="utf-8") as f:
                await f.write(content)
        else:
            async with aiofiles.open(diary_path, "r", encoding="utf-8") as f:
                existing = await f.read()
            separator = "\n\n" if existing and not existing.endswith("\n\n") else ""
            if existing.endswith("\n") and not existing.endswith("\n\n"):
                separator = "\n"
            async with aiofiles.open(diary_path, "a", encoding="utf-8") as f:
                await f.write(f"{separator}{entry}")

        return diary_path

    async def run_once(self, force: bool = False) -> Dict[str, Any]:
        """
        Executes a single bounded autonomous reflection cycle.

        When `force=False`, requires `self.enabled` to be True and player
        inactivity >= `self.min_idle_seconds`.
        """
        async with self._run_lock:
            now = self._now()
            if not force and not self.enabled:
                return {"ran": False, "reason": "disabled"}

            episodes = await self.store.get_recent_episodes(limit=10)
            idle_seconds = self._compute_idle_seconds(now, episodes)

            if not force:
                if idle_seconds is None and self.min_idle_seconds > 0:
                    return {"ran": False, "reason": "no_activity_history"}
                if idle_seconds is not None and idle_seconds < self.min_idle_seconds:
                    return {
                        "ran": False,
                        "reason": "not_idle_enough",
                        "idle_seconds": round(idle_seconds, 1),
                        "min_idle_seconds": self.min_idle_seconds,
                    }

            # Очищаем устаревшие session-факты (>24ч) перед ночным/дневным циклом
            if hasattr(self.store, "prune_expired_sessions"):
                try:
                    await self.store.prune_expired_sessions(max_age_hours=24)
                except Exception as exc:
                    logger.debug("Session fact pruning skipped: %s", exc)

            # При простое >= 4 часов раз в день записываем "### Итоги дня" (Daily Summarizer)
            daily_summary_path: Optional[Path] = None
            if idle_seconds is not None and idle_seconds >= 4 * 3600:
                try:
                    daily_summary_path = await self.maybe_write_daily_summary(
                        now=now,
                        force=False,
                        episodes=episodes,
                        idle_seconds=idle_seconds,
                    )
                except Exception as exc:
                    logger.warning("Daily summary hook failed: %s", exc)

            # Ночной режим «сновидений» (23:00–07:00): максимум 2 сна за ночь с паузой >= 3 ч
            dream_mode = self._is_night_dream_window(now)
            if dream_mode:
                nkey = self._night_key(now)
                if self._last_dream_night_key != nkey:
                    self._last_dream_night_key = nkey
                    self._dreams_this_night = 0
                if not force:
                    too_many_dreams = self._dreams_this_night >= 2
                    too_soon = (
                        self._last_dream_at is not None
                        and (now - self._last_dream_at).total_seconds() < 3 * 3600
                    )
                    if too_many_dreams or too_soon:
                        return {
                            "ran": False,
                            "reason": "dream_cooldown",
                            "mode": "dream",
                            "dreams_this_night": self._dreams_this_night,
                            "daily_summary_path": str(daily_summary_path) if daily_summary_path else None,
                        }

            facts = await self._get_active_facts(limit=15)
            core_memory = await self.store.get_core_memory()

            if self.mood_engine is not None and hasattr(self.mood_engine, "update_from_context"):
                try:
                    aff = getattr(core_memory, "affection_level", None) if core_memory else None
                    self.mood_engine.update_from_context(affection=aff, now=now)
                except Exception:
                    logger.warning("IdleLoop could not update mood context")

            messages = self._build_reflection_messages(
                core_memory=core_memory,
                episodes=episodes,
                facts=facts,
                idle_seconds=idle_seconds,
                dream_mode=dream_mode,
            )

            tools_used: List[str] = []
            raw_reply: Optional[str] = None
            try:
                if (
                    self.tool_registry is not None
                    and self.max_tool_steps > 0
                    and hasattr(self.llm, "generate_with_tools")
                ):
                    from backend.agent.tools_registry import IDLE_TOOL_NAMES

                    tool_specs = self.tool_registry.specs(allowed_names=IDLE_TOOL_NAMES)
                    working_messages: List[Dict[str, Any]] = list(messages)
                    for step in range(self.max_tool_steps):
                        turn = await self.llm.generate_with_tools(
                            working_messages,
                            tools=tool_specs,
                            temperature=0.75,
                            max_tokens=500,
                        )
                        if not isinstance(turn, dict):
                            raw_reply = str(turn or "")
                            break
                        calls = turn.get("tool_calls") or []
                        if not calls:
                            raw_reply = str(turn.get("content") or "")
                            break
                        working_messages.append(
                            {
                                "role": "assistant",
                                "content": turn.get("content") or "",
                                "tool_calls": calls,
                            }
                        )
                        for call in calls:
                            fn = call.get("function") or {}
                            name = str(fn.get("name") or "")
                            call_id = str(call.get("id") or f"idle_call_{step}")
                            raw_args = fn.get("arguments") or "{}"
                            try:
                                parsed_args = (
                                    json.loads(raw_args)
                                    if isinstance(raw_args, str)
                                    else dict(raw_args)
                                )
                            except Exception:
                                parsed_args = {}
                            if name not in IDLE_TOOL_NAMES:
                                tool_out = f"[tool '{name}' is not allowed in IdleLoop]"
                            else:
                                try:
                                    tool_out = await self.tool_registry.execute(
                                        name, parsed_args
                                    )
                                except Exception as tool_exc:
                                    tool_out = f"[tool error: {tool_exc}]"
                                tools_used.append(name)
                                try:
                                    from backend.security.action_log import log_action

                                    log_action(
                                        "idle",
                                        "idle.tool_step",
                                        actor="monika",
                                        details={"tool": name, "step": step + 1},
                                    )
                                except Exception:
                                    pass
                            working_messages.append(
                                {
                                    "role": "tool",
                                    "tool_call_id": call_id,
                                    "name": name,
                                    "content": str(tool_out),
                                }
                            )
                    if raw_reply is None:
                        raw_reply = await self.llm.generate(
                            working_messages, temperature=0.75, max_tokens=500
                        )
                else:
                    raw_reply = await self.llm.generate(
                        messages, temperature=0.75, max_tokens=500
                    )
            except Exception as exc:
                self._last_error = str(exc)
                logger.warning("Idle reflection LLM call failed: %s", exc)
                return {"ran": False, "reason": "llm_error", "error": str(exc)}

            if not raw_reply or "небольшие помехи в канале связи" in raw_reply:
                self._last_error = "LLM unavailable"
                return {"ran": False, "reason": "llm_unavailable"}

            reflection, welcome_note = _parse_reflection_response(raw_reply)
            if not reflection:
                self._last_error = "Empty reflection output"
                return {"ran": False, "reason": "empty_reflection"}

            diary_path = await self._append_diary_reflection(reflection, now, dream_mode=dream_mode)

            self.last_reflection = reflection
            self.last_mode = "dream" if dream_mode else "reflection"
            if dream_mode:
                self._dreams_this_night += 1
                self._last_dream_at = now
            if welcome_note:
                self.welcome_back_note = welcome_note
            self.cycles_completed += 1
            self.last_run_at = now
            self.last_diary_file = str(diary_path)
            self._last_error = None

            try:
                from backend.security.action_log import log_action

                log_action(
                    "idle",
                    "idle.dream.done" if dream_mode else "idle.reflection.done",
                    actor="monika",
                    details={
                        "force": force,
                        "mode": self.last_mode,
                        "cycles_completed": self.cycles_completed,
                        "diary_file": diary_path.name,
                        "has_welcome_back": bool(welcome_note),
                        "tools_used": tools_used,
                    },
                )
            except Exception:
                pass

            return {
                "ran": True,
                "mode": self.last_mode,
                "reflection": reflection,
                "welcome_back_note": welcome_note,
                "diary_path": str(diary_path),
                "daily_summary_path": str(daily_summary_path) if daily_summary_path else None,
                "cycles_completed": self.cycles_completed,
                "tools_used": tools_used,
                "timestamp": now.isoformat(),
            }

    async def maybe_write_daily_summary(
        self,
        now: Optional[datetime] = None,
        force: bool = False,
        *,
        episodes: Optional[List[Any]] = None,
        idle_seconds: Optional[float] = None,
    ) -> Optional[Path]:
        """
        Daily Summarizer (по мотивам girl-agent daily-summarizer.ts):
        при простое >= 4 часов (или force=True) 1 раз в день записывает краткие итоги дня
        от первого лица Моники в memory_diary/YYYY-MM-DD.md.
        """
        ts = _ensure_aware(now) if now is not None else self._now()
        date_key = ts.strftime("%Y-%m-%d")
        if not force and self._last_daily_summary_date == date_key:
            return None

        if episodes is None:
            try:
                episodes = await self.store.get_recent_episodes(limit=20)
            except Exception:
                episodes = []
        if not episodes:
            return None

        if not force:
            computed_idle = (
                idle_seconds if idle_seconds is not None else self._compute_idle_seconds(ts, episodes)
            )
            if computed_idle is None or computed_idle < 4 * 3600:
                return None

        lines = []
        for ep in episodes[-12:]:
            u = (ep.user_input_raw or "").strip()
            a = (ep.agent_response_raw or "").strip()
            if u and u != "[Игрок молчит за столом]":
                lines.append(f"Игрок: {u[:150]}")
            if a:
                lines.append(f"Моника: {a[:180]}")
        if not lines:
            return None

        prompt = [
            {
                "role": "system",
                "content": (
                    "Ты — личный дневник Моники. По переписке за день напиши короткую тёплую сводку (3–4 предложения) "
                    "от первого лица: о чём говорили, что нового узнала об игроке, какое ощущение осталось от дня и главный момент."
                ),
            },
            {"role": "user", "content": "\n".join(lines)},
        ]
        try:
            summary_text = await self.llm.generate(prompt, temperature=0.5, max_tokens=260)
        except Exception as exc:
            logger.debug("Daily summary generation skipped: %s", exc)
            return None

        cleaned = _clean_text(summary_text or "")
        if not cleaned or "небольшие помехи в канале связи" in cleaned:
            return None

        self.diary_dir.mkdir(parents=True, exist_ok=True)
        diary_path = self.diary_dir / f"{date_key}.md"
        header = f"\n\n### Итоги дня ({ts.strftime('%H:%M')})\n{cleaned}\n"
        if not diary_path.exists() or diary_path.stat().st_size == 0:
            async with aiofiles.open(diary_path, "w", encoding="utf-8") as fh:
                await fh.write(f"# 📖 Дневник Моники — {date_key}{header}")
        else:
            async with aiofiles.open(diary_path, "a", encoding="utf-8") as fh:
                await fh.write(header)
        self._last_daily_summary_date = date_key
        try:
            from backend.security.action_log import log_action

            log_action(
                "idle",
                "idle.daily_summary.done",
                actor="monika",
                details={"diary_file": diary_path.name, "force": force},
            )
        except Exception:
            pass
        return diary_path

    def consume_welcome_back(self) -> Optional[str]:
        """Returns and clears the pending welcome-back note (one-shot)."""
        note = self.welcome_back_note
        self.welcome_back_note = None
        return note

    def status(self) -> Dict[str, Any]:
        """Returns current IdleLoop configuration and telemetry."""
        return {
            "enabled": self.enabled,
            "running": bool(self._task is not None and not self._task.done()),
            "idle_interval_seconds": self.idle_interval_seconds,
            "min_idle_seconds": self.min_idle_seconds,
            "cycles_completed": self.cycles_completed,
            "last_mode": self.last_mode,
            "last_reflection": self.last_reflection,
            "has_welcome_back_note": bool(self.welcome_back_note),
            "welcome_back_note": self.welcome_back_note,
            "last_diary_file": self.last_diary_file,
            "last_daily_summary_date": self._last_daily_summary_date,
            "dreams_this_night": self._dreams_this_night,
            "last_run_at": self.last_run_at.isoformat() if self.last_run_at else None,
            "last_activity_at": (
                self._last_activity_at.isoformat() if self._last_activity_at else None
            ),
            "last_error": self._last_error,
        }


class ToggleIdleRequest(BaseModel):
    enabled: Optional[bool] = None


def idle_router(loop_provider: Callable[[], Optional[IdleLoop]]) -> APIRouter:
    """FastAPI router for observing and controlling Monika's background IdleLoop."""
    router = APIRouter(tags=["idle"])

    def _get_loop() -> IdleLoop:
        loop = loop_provider()
        if loop is None:
            raise HTTPException(status_code=503, detail="Idle loop unavailable")
        return loop

    @router.get("/api/idle/status")
    async def idle_status_endpoint():
        loop = _get_loop()
        return {"status": "ok", **loop.status()}

    @router.post("/api/idle/trigger")
    async def idle_trigger_endpoint():
        loop = _get_loop()
        result = await loop.run_once(force=True)
        return {"status": "ok", **result}

    @router.post("/api/idle/toggle")
    async def idle_toggle_endpoint(req: Optional[ToggleIdleRequest] = None):
        loop = _get_loop()
        if req is not None and req.enabled is not None:
            loop.enabled = bool(req.enabled)
        else:
            loop.enabled = not loop.enabled
        return {"status": "ok", **loop.status()}

    return router
