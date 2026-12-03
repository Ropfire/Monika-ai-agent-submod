"""Validated tool registry shared by the agent loop, IdleLoop, MCP, and HTTP adapters."""
import asyncio
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

from backend.embodiment.actions import normalize_actions
from backend.memory.models import Fact
from backend.security.guard import SecurityGuard
from backend.tools import (
    file_reader,
    notes_manager,
    system_observer,
    weather_and_date,
    web_fetch,
    web_search,
)


class ToolError(Exception):
    pass


# Curated subsets for bounded autonomous turns
PROACTIVE_TOOL_NAMES = frozenset({
    "search_web",
    "get_weather",
    "get_date_context",
    "search_memory",
    "read_diary",
    "list_reminders",
    "mas_action",
})

IDLE_TOOL_NAMES = frozenset({
    "search_web",
    "fetch_url",
    "read_diary",
    "write_note",
    "search_memory",
})


class ToolRegistry:
    """
    Every tool call is validated, permission-checked and audited.
    Execution tools are intentionally absent in this phase.
    """

    def __init__(
        self,
        guard: SecurityGuard,
        notes_dir: Path,
        reminder_store: Optional[Any] = None,
        memory_store: Optional[Any] = None,
        perception_provider: Optional[Callable[[], Any]] = None,
        diary_dir: Optional[Path] = None,
    ):
        self.guard = guard
        self.notes = notes_manager.NotesManager(notes_dir)
        self.reminder_store = reminder_store
        self.memory_store = memory_store
        self.perception_provider = perception_provider
        self.diary_dir = Path(diary_dir) if diary_dir is not None else Path(notes_dir).parent

    @property
    def names(self) -> List[str]:
        return [spec["function"]["name"] for spec in self.specs()]

    def describe(self) -> List[Dict[str, Any]]:
        """Public, secret-free description used by the dashboard and /api/tools."""
        return [
            {
                "name": spec["function"]["name"],
                "description": spec["function"]["description"],
                "allowed": self.guard.is_allowed(spec["function"]["name"]),
            }
            for spec in self.specs()
        ]

    def specs(self, allowed_names: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
        all_specs = [
            {
                "type": "function",
                "function": {
                    "name": "read_file",
                    "description": "Прочитать фрагмент текстового файла проекта или дневника на сервере",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "offset": {"type": "integer", "minimum": 0},
                            "limit": {"type": "integer", "minimum": 1, "maximum": 2000},
                        },
                        "required": ["path"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "list_dir",
                    "description": "Показать содержимое каталога проекта или дневника на сервере",
                    "parameters": {
                        "type": "object",
                        "properties": {"path": {"type": "string"}},
                        "required": ["path"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "search_web",
                    "description": "Найти актуальную информацию, факты, игры или новости в интернете",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string"},
                            "limit": {"type": "integer", "minimum": 1, "maximum": 10},
                        },
                        "required": ["query"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "fetch_url",
                    "description": "Безопасно прочитать текст публичной веб-страницы или статьи по http/https ссылке",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "url": {"type": "string"},
                            "max_chars": {"type": "integer", "minimum": 200, "maximum": 8000},
                        },
                        "required": ["url"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "get_weather",
                    "description": "Узнать текущую реальную погоду в городе игрока или любом указанном городе",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "city": {"type": "string", "description": "Название города (если не указано — берётся город игрока)"},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "get_date_context",
                    "description": "Узнать точное текущее время, день недели, длительность и памятные даты отношений",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "system_info",
                    "description": "Узнать состояние ПК игрока (окно, CPU/RAM, батарея из телеметрии) и время сервера",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "write_note",
                    "description": "Записать личную заметку Моники",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "body": {"type": "string"},
                        },
                        "required": ["title", "body"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "read_note",
                    "description": "Прочитать личную заметку Моники",
                    "parameters": {
                        "type": "object",
                        "properties": {"title": {"type": "string"}},
                        "required": ["title"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "list_notes",
                    "description": "Перечислить личные заметки Моники",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "set_reminder",
                    "description": "Создать напоминание или зафиксировать обещание игрока",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "text": {"type": "string", "description": "Текст напоминания или обещания"},
                            "due_at": {
                                "type": "string",
                                "description": "Опциональная дата/время в формате ISO-8601 (UTC)",
                            },
                        },
                        "required": ["text"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "list_reminders",
                    "description": "Показать список напоминаний и обещаний",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "status": {
                                "type": "string",
                                "enum": ["pending", "completed", "all"],
                            },
                            "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "complete_reminder",
                    "description": "Отметить напоминание или обещание выполненным по ID",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "reminder_id": {"type": "string", "description": "Полный UUID или префикс (>=8 символов)"},
                        },
                        "required": ["reminder_id"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "search_memory",
                    "description": "Найти конкретные факты, предпочтения или прошлые разговоры в долговременной памяти Моники",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string"},
                            "limit": {"type": "integer", "minimum": 1, "maximum": 15},
                        },
                        "required": ["query"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "remember_fact",
                    "description": "Явно запомнить важный факт, предпочтение, правило или веху об игроке в долговременной памяти",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "content": {"type": "string", "description": "Краткая формулировка факта"},
                            "kind": {"type": "string", "enum": ["fact", "preference", "rule", "milestone"]},
                            "category": {"type": "string"},
                            "importance": {"type": "number", "minimum": 0.1, "maximum": 1.0},
                        },
                        "required": ["content"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "read_diary",
                    "description": "Посмотреть список записей личного дневника Моники или прочитать конкретный файл дневника",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "filename": {"type": "string", "description": "Имя файла (например 2026-11-26.md); без него вернёт список"},
                            "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "mas_action",
                    "description": "Выполнить игровое действие в комнате Spaceroom MAS (погода, музыка, острова, мини-игра, смена образа, объятие/поцелуй)",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action": {
                                "type": "string",
                                "description": "Одно из: weather:clear|rain|snow|thunder|overcast, music:piano|monika|your_reality|silence|stop, islands, minigame:pong|chess|nou|hangman, clothes, hair, kiss, hug",
                            },
                        },
                        "required": ["action"],
                    },
                },
            },
        ]
        if allowed_names is None:
            return all_specs
        allowed_set = set(allowed_names)
        return [s for s in all_specs if s["function"]["name"] in allowed_set]

    async def execute(self, name: str, args: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        args = args or {}
        if not isinstance(args, dict):
            raise ToolError("Аргументы инструмента должны быть объектом")
        if not self.guard.check(name, args):
            raise ToolError("Действие запрещено профилем безопасности: %s" % name)

        if name in ("set_reminder", "list_reminders", "complete_reminder"):
            return await self._dispatch_reminder(name, args)
        if name in ("search_memory", "remember_fact", "get_date_context", "get_weather"):
            return await self._dispatch_async_tools(name, args)

        try:
            return await asyncio.to_thread(self._dispatch, name, args)
        except (
            file_reader.FileAccessError,
            notes_manager.NotesError,
            web_search.SearchError,
            web_fetch.FetchError,
            weather_and_date.WeatherError,
        ) as exc:
            raise ToolError(str(exc))

    async def _dispatch_async_tools(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        if name == "get_date_context":
            core = await self.memory_store.get_core_memory() if self.memory_store is not None else None
            return weather_and_date.get_date_context(core_memory=core)

        if name == "get_weather":
            city = args.get("city")
            default_city = None
            if (not city or not str(city).strip()) and self.memory_store is not None:
                try:
                    core = await self.memory_store.get_core_memory()
                    default_city = (core.active_player_preferences or {}).get("geolocation")
                except Exception:
                    default_city = None
            try:
                return await asyncio.to_thread(
                    weather_and_date.get_weather,
                    str(city).strip() if city else None,
                    default_city,
                )
            except weather_and_date.WeatherError as exc:
                raise ToolError(str(exc))

        if self.memory_store is None:
            raise ToolError("Хранилище памяти недоступно")

        if name == "search_memory":
            query = self._str(args, "query")
            limit = max(1, min(self._int(args, "limit", 6), 15))
            facts = await self.memory_store.recall_facts(query=query, limit=limit)
            episodes = await self.memory_store.get_recent_episodes(limit=10)
            q_low = query.lower()
            matched_eps = [
                {
                    "ts": ep.timestamp.isoformat(),
                    "user": (ep.user_input_raw or "")[:140],
                    "monika": (ep.agent_response_raw or "")[:140],
                }
                for ep in episodes
                if q_low in (ep.user_input_raw or "").lower() or q_low in (ep.agent_response_raw or "").lower()
            ][:4]
            return {
                "facts": [
                    {
                        "id": getattr(f, "id", getattr(getattr(f, "fact", None), "id", "")),
                        "kind": getattr(f, "kind", getattr(getattr(f, "fact", None), "kind", "fact")),
                        "content": getattr(f, "content", getattr(getattr(f, "fact", None), "content", str(f))),
                    }
                    for f in facts
                ],
                "episodes": matched_eps,
            }

        if name == "remember_fact":
            content = self._str(args, "content")
            kind = str(args.get("kind") or "fact").strip().lower()
            if kind not in ("fact", "preference", "rule", "milestone"):
                kind = "fact"
            category = str(args.get("category") or "general").strip()[:48] or "general"
            try:
                imp = max(0.1, min(1.0, float(args.get("importance", 0.75))))
            except (TypeError, ValueError):
                imp = 0.75
            fact = Fact(
                content=content[:300],
                category=category,
                kind=kind,
                importance=imp,
                confidence=0.95,
                source="monika_tool",
                cue=content[:40],
                tags=[category, kind],
            )
            fact_id = await self.memory_store.remember_fact(fact)
            return {"status": "remembered", "fact_id": fact_id, "kind": kind, "content": fact.content}

        raise ToolError("Неизвестный инструмент: %s" % name)

    async def _dispatch_reminder(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        if self.reminder_store is None:
            raise ToolError("Хранилище напоминаний недоступно")
        try:
            if name == "set_reminder":
                text = self._str(args, "text")
                due_at = args.get("due_at")
                if due_at is not None and not isinstance(due_at, str):
                    raise ToolError("Параметр 'due_at' должен быть строкой ISO-8601")
                reminder = await self.reminder_store.add(
                    text=text,
                    due_at=due_at.strip() if isinstance(due_at, str) and due_at.strip() else None,
                    source="chat",
                )
                return {"status": "created", "reminder": reminder}
            if name == "list_reminders":
                status_raw = args.get("status", "pending")
                status = str(status_raw).strip() if status_raw is not None else "pending"
                limit = self._int(args, "limit", 20)
                items = await self.reminder_store.list_reminders(status=status or "pending", limit=limit)
                return {"reminders": items, "count": len(items)}
            if name == "complete_reminder":
                rid = self._str(args, "reminder_id")
                completed = await self.reminder_store.complete(rid)
                return {"completed": bool(completed), "reminder_id": rid}
        except ValueError as exc:
            raise ToolError(str(exc))
        raise ToolError("Неизвестный инструмент: %s" % name)

    def _read_diary_safe(self, filename: Optional[str], limit: int) -> Dict[str, Any]:
        from backend.dashboard.router import list_diary_files, resolve_safe_diary_path

        if not filename or not str(filename).strip():
            files = list_diary_files(self.diary_dir)[: max(1, min(limit, 20))]
            return {"files": files, "count": len(files)}
        try:
            target, rel_name, kind = resolve_safe_diary_path(self.diary_dir, str(filename).strip())
        except Exception as exc:
            raise ToolError(f"Некорректный путь дневника: {exc}")
        if not target.is_file():
            raise ToolError("Файл дневника не найден")
        content = target.read_text(encoding="utf-8", errors="replace")
        return {
            "filename": rel_name,
            "kind": kind,
            "content": content[-4000:],
            "truncated": len(content) > 4000,
        }

    def _dispatch(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        if name == "read_file":
            return file_reader.read_text_file(
                self._str(args, "path"),
                offset=self._int(args, "offset", 0),
                limit=self._int(args, "limit", 400),
            )
        if name == "list_dir":
            return file_reader.list_directory(self._str(args, "path"))
        if name == "search_web":
            return {"results": web_search.search_web(
                self._str(args, "query"), self._int(args, "limit", 5))}
        if name == "fetch_url":
            return web_fetch.fetch_url(
                self._str(args, "url"),
                max_chars=self._int(args, "max_chars", 3000),
            )
        if name == "system_info":
            snap = None
            if callable(self.perception_provider):
                try:
                    svc = self.perception_provider()
                    if svc is not None and hasattr(svc, "latest"):
                        snap = svc.latest() or None
                except Exception:
                    snap = None
            return system_observer.get_system_info(perception_snapshot=snap)
        if name == "write_note":
            return self.notes.write_note(self._str(args, "title"), self._str(args, "body"))
        if name == "read_note":
            return self.notes.read_note(self._str(args, "title"))
        if name == "list_notes":
            return {"notes": self.notes.list_notes()}
        if name == "read_diary":
            return self._read_diary_safe(args.get("filename"), self._int(args, "limit", 8))
        if name == "mas_action":
            raw = self._str(args, "action")
            normalized = normalize_actions([raw])
            if not normalized:
                raise ToolError(f"Недопустимое игровое действие MAS: {raw}")
            act = normalized[0]
            formatted = (
                act["value"]
                if act["type"] == "affection"
                else (f"{act['type']}:{act['value']}" if act.get("value") else act["type"])
            )
            return {"queued": True, "action": formatted}
        raise ToolError("Неизвестный инструмент: %s" % name)

    @staticmethod
    def _str(args: Dict[str, Any], key: str) -> str:
        value = args.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ToolError("Параметр '%s' обязателен" % key)
        return value.strip()

    @staticmethod
    def _int(args: Dict[str, Any], key: str, default: int) -> int:
        value = args.get(key, default)
        try:
            return int(value)
        except (TypeError, ValueError):
            raise ToolError("Параметр '%s' должен быть числом" % key)
