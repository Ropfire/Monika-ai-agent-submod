"""Validated tool registry shared by the agent loop, IdleLoop, MCP, and HTTP adapters."""
import asyncio
import time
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
    "request_screen_glance",
    "search_screen_memory",
})

IDLE_TOOL_NAMES = frozenset({
    "search_web",
    "fetch_url",
    "read_diary",
    "write_note",
    "search_memory",
    "search_screen_memory",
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
        vision_provider: Optional[Callable[[], Any]] = None,
        smarthome_provider: Optional[Callable[[], Any]] = None,
    ):
        self.guard = guard
        self.notes = notes_manager.NotesManager(notes_dir)
        self.reminder_store = reminder_store
        self.memory_store = memory_store
        self.perception_provider = perception_provider
        self.diary_dir = Path(diary_dir) if diary_dir is not None else Path(notes_dir).parent
        self.vision_provider = vision_provider
        self.smarthome_provider = smarthome_provider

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
                    "description": "Найти факты, цели, привычки, историю изменений или прошлые разговоры в долговременной памяти",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string"},
                            "scope": {"type": "string", "enum": ["user", "agent", "session", "all"]},
                            "kind": {"type": "string", "enum": ["fact", "preference", "rule", "milestone", "intent", "procedural"]},
                            "include_history": {"type": "boolean", "description": "Включать устаревшие версии фактов (как было раньше)"},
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
                    "description": "Явно запомнить важный факт, вкус, правило, цель (intent), привычку (procedural) или собственное обещание Моники (scope=agent)",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "content": {"type": "string", "description": "Краткая формулировка факта"},
                            "kind": {"type": "string", "enum": ["fact", "preference", "rule", "milestone", "intent", "procedural"]},
                            "scope": {"type": "string", "enum": ["user", "agent", "session"]},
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
            {
                "type": "function",
                "function": {
                    "name": "request_screen_glance",
                    "description": "Попросить свежий взгляд на экран игрока (если включено зрение и выключен режим приватности), чтобы увидеть интерфейс или игру",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "reason": {"type": "string", "description": "Краткая причина, что именно хочешь посмотреть на экране"},
                            "target": {"type": "string", "enum": ["active_monitor", "non_mas", "primary", "all"]},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "search_screen_memory",
                    "description": "Найти прошлые сессии активности за ПК и наблюдения с экрана по названию игры, сайта или теме",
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
        ]
        sh = self.smarthome_provider() if callable(self.smarthome_provider) else None
        if sh is not None and getattr(sh, "enabled", False):
            all_specs.extend([
                {
                    "type": "function",
                    "function": {
                        "name": "ha_list_devices",
                        "description": "Показать список доступных устройств умного дома Home Assistant (состояния и права)",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "domain": {"type": "string", "description": "Необязательный фильтр домена (light, switch, climate, media_player, sensor, person, scene)"},
                                "area": {"type": "string", "description": "Необязательный фильтр по названию комнаты или устройства"},
                            },
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "ha_get_state",
                        "description": "Узнать детальное состояние и атрибуты конкретного устройства или датчика Home Assistant",
                        "parameters": {
                            "type": "object",
                            "properties": {"entity_id": {"type": "string"}},
                            "required": ["entity_id"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "ha_control_device",
                        "description": "Управлять устройством Home Assistant (свет, розетка, климат, медиаплеер или речь на Яндекс Станции/Алисе)",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "entity_id": {"type": "string"},
                                "action": {
                                    "type": "string",
                                    "enum": [
                                        "turn_on",
                                        "turn_off",
                                        "toggle",
                                        "set_temperature",
                                        "media_play_pause",
                                        "media_pause",
                                        "media_play",
                                        "media_next_track",
                                        "volume_set",
                                        "play_media",
                                        "tts_say",
                                    ],
                                },
                                "brightness_pct": {"type": "integer", "minimum": 0, "maximum": 100, "description": "Яркость в процентах 0-100"},
                                "brightness": {"type": "integer", "minimum": 0, "maximum": 255},
                                "rgb_color": {"type": "array", "items": {"type": "integer", "minimum": 0, "maximum": 255}, "minItems": 3, "maxItems": 3},
                                "temperature": {"type": "number"},
                                "volume_level": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                                "media_content_id": {"type": "string", "description": "Текст для озвучки Алисой или ID/URL медиа"},
                                "media_content_type": {"type": "string", "description": "Для озвучки на Яндекс Станции: text (сказать вслух), dialog или command"},
                                "idempotency_key": {"type": "string"},
                            },
                            "required": ["entity_id", "action"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "ha_activate_scene",
                        "description": "Активировать сцену или скрипт Home Assistant (scene.* или script.*)",
                        "parameters": {
                            "type": "object",
                            "properties": {"entity_id": {"type": "string"}},
                            "required": ["entity_id"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "ha_camera_snapshot",
                        "description": "Посмотреть текстовое описание кадра с разрешённой камеры Home Assistant через VisionAnalyzer",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "entity_id": {"type": "string"},
                                "question": {"type": "string"},
                            },
                            "required": ["entity_id"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "capability_search",
                        "description": "Найти дополнительные возможности шлюза умного дома/MCP по запросу",
                        "parameters": {
                            "type": "object",
                            "properties": {"query": {"type": "string"}},
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "capability_call",
                        "description": "Вызвать возможность, найденную через capability_search",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "args": {"type": "object"},
                                "idempotency_key": {"type": "string"},
                            },
                            "required": ["name"],
                        },
                    },
                },
            ])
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
        if name in ("ha_list_devices", "ha_get_state", "ha_control_device", "ha_activate_scene", "ha_camera_snapshot", "capability_search", "capability_call"):
            return await self._dispatch_smarthome(name, args)
        if name in ("search_memory", "remember_fact", "get_date_context", "get_weather", "request_screen_glance", "search_screen_memory"):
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

        if name == "request_screen_glance":
            va = self.vision_provider() if callable(self.vision_provider) else None
            if va is None:
                return {"available": False, "error": "Модуль зрения недоступен"}
            reason = str(args.get("reason") or "Взглянуть на экран")[:160]
            target = str(args.get("target") or "active_monitor")[:32]
            started_mono = time.monotonic()
            try:
                req = va.request_glance(reason=reason, target=target, ttl_seconds=75.0)
            except Exception as exc:
                return {"available": False, "reason": str(exc)}
            res = await va.wait_for_glance_result(req["request_id"], timeout=32.0)
            if not (res and res.get("summary")) and getattr(va, "last_summary", None):
                updated_mono = float(getattr(va, "_last_updated_mono", 0.0) or 0.0)
                if updated_mono >= started_mono:
                    res = {
                        "summary": va.last_summary,
                        "updated_at": va.last_updated,
                        "model": getattr(va, "_last_model_used", None),
                    }
            if res and res.get("summary"):
                return {
                    "available": True,
                    "summary": res.get("summary"),
                    "updated_at": res.get("updated_at"),
                    "model": res.get("model"),
                }
            return {
                "available": False,
                "queued": True,
                "note": "Запрос отправлен клиенту ПК, но свежий кадр пока не поступил",
            }

        if self.memory_store is None:
            raise ToolError("Хранилище памяти недоступно")

        if name == "search_screen_memory":
            query = self._str(args, "query")
            limit = max(1, min(self._int(args, "limit", 6), 15))
            if hasattr(self.memory_store, "search_screen_memory"):
                sessions = await self.memory_store.search_screen_memory(query=query, limit=limit)
            else:
                sessions = []
            return {"sessions": sessions, "count": len(sessions)}

        if name == "search_memory":
            query = self._str(args, "query")
            limit = max(1, min(self._int(args, "limit", 6), 15))
            scope_arg = str(args.get("scope") or "").strip().lower() or None
            kind_arg = str(args.get("kind") or "").strip().lower() or None
            include_history = bool(args.get("include_history", False))
            recall_kwargs: Dict[str, Any] = {"query": query, "limit": limit}
            if scope_arg and scope_arg != "all":
                recall_kwargs["scope"] = scope_arg
            if kind_arg:
                recall_kwargs["kinds"] = [kind_arg]
            try:
                facts = await self.memory_store.recall_facts(**recall_kwargs)
            except TypeError:
                facts = await self.memory_store.recall_facts(query=query, limit=limit)

            history_entries: List[Dict[str, Any]] = []
            if include_history and hasattr(self.memory_store, "get_fact_history"):
                seen_ids = set()
                for item in facts[:3]:
                    fid = getattr(item, "id", getattr(getattr(item, "fact", None), "id", ""))
                    if not fid:
                        continue
                    try:
                        chain = await self.memory_store.get_fact_history(fid)
                    except Exception:
                        chain = []
                    for hf in chain:
                        if hf.id in seen_ids:
                            continue
                        seen_ids.add(hf.id)
                        if hf.status != "active":
                            history_entries.append({
                                "id": hf.id,
                                "status": hf.status,
                                "kind": hf.kind,
                                "content": hf.content,
                                "valid_from": hf.valid_from.isoformat() if hf.valid_from else None,
                                "valid_to": hf.valid_to.isoformat() if hf.valid_to else None,
                            })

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
            out_dict: Dict[str, Any] = {
                "facts": [
                    {
                        "id": getattr(f, "id", getattr(getattr(f, "fact", None), "id", "")),
                        "kind": getattr(f, "kind", getattr(getattr(f, "fact", None), "kind", "fact")),
                        "scope": getattr(f, "scope", getattr(getattr(f, "fact", None), "scope", "user")),
                        "content": getattr(f, "content", getattr(getattr(f, "fact", None), "content", str(f))),
                    }
                    for f in facts
                ],
                "episodes": matched_eps,
            }
            if history_entries:
                out_dict["history"] = history_entries
            return out_dict

        if name == "remember_fact":
            content = self._str(args, "content")
            kind = str(args.get("kind") or "fact").strip().lower()
            if kind not in ("fact", "preference", "rule", "milestone", "intent", "procedural"):
                kind = "fact"
            scope = str(args.get("scope") or "user").strip().lower()
            if scope not in ("user", "agent", "session"):
                scope = "user"
            category = str(args.get("category") or "general").strip()[:48] or "general"
            try:
                imp = max(0.1, min(1.0, float(args.get("importance", 0.75))))
            except (TypeError, ValueError):
                imp = 0.75
            fact = Fact(
                content=content[:300],
                category=category,
                kind=kind,
                scope=scope,
                importance=imp,
                confidence=0.95,
                source="monika_tool",
                cue=content[:40],
                tags=[category, kind, scope],
            )
            fact_id = await self.memory_store.remember_fact(fact)
            return {"status": "remembered", "fact_id": fact_id, "kind": kind, "scope": scope, "content": fact.content}

        raise ToolError("Неизвестный инструмент: %s" % name)

    async def _dispatch_smarthome(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        sh = self.smarthome_provider() if callable(self.smarthome_provider) else None
        if sh is None or not getattr(sh, "enabled", False):
            raise ToolError("Интеграция Home Assistant сейчас выключена или не настроена")
        try:
            if name == "ha_list_devices":
                items = sh.list_devices(domain=args.get("domain"), area=args.get("area"))
                return {"devices": items[:60], "count": len(items)}
            if name == "ha_get_state":
                return await sh.get_state(self._str(args, "entity_id"))
            if name == "ha_control_device":
                return await sh.call_service(
                    self._str(args, "entity_id"),
                    self._str(args, "action"),
                    params={
                        "brightness_pct": args.get("brightness_pct"),
                        "brightness": args.get("brightness"),
                        "rgb_color": args.get("rgb_color"),
                        "temperature": args.get("temperature"),
                        "volume_level": args.get("volume_level"),
                        "media_content_id": args.get("media_content_id"),
                        "media_content_type": args.get("media_content_type"),
                    },
                    idempotency_key=args.get("idempotency_key"),
                )
            if name == "ha_activate_scene":
                eid = self._str(args, "entity_id")
                return await sh.call_service(eid, "turn_on")
            if name == "ha_camera_snapshot":
                return await sh.analyze_camera_snapshot(self._str(args, "entity_id"), question=args.get("question"))
            if name == "capability_search":
                return {"capabilities": sh.gateway.search(str(args.get("query") or ""))}
            if name == "capability_call":
                return await sh.gateway.call(
                    self._str(args, "name"),
                    args.get("args") or {},
                    idempotency_key=args.get("idempotency_key"),
                )
        except ToolError:
            raise
        except Exception as exc:
            raise ToolError(str(exc)) from exc
        raise ToolError("Неизвестный инструмент HA: %s" % name)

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
