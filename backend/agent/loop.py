import asyncio
import json
import logging
import random
import time
import uuid
from typing import Dict, Any, Optional, List, Tuple

from backend.agent.anti_repeat import ProactiveAntiRepeat
from backend.agent.conversation_compact import ConversationCompact
from backend.agent.daily_life import SpaceroomDailyLife
from backend.agent.expression_parser import ExpressionParser
from backend.agent.llm_client import LLMClient
from backend.agent.lorebook import WardrobeLorebook
from backend.agent.prompts import (
    format_monika_prompt,
    format_proactive_prompt,
    format_renpy_emphasis,
)
from backend.agent.screen_comment_guard import (
    filter_proactive_topics_for_prompt,
    project_screen_history,
)
from backend.agent.slop_filter import filter_history_slop
from backend.embodiment.actions import normalize_actions
from backend.memory.base import MemoryStore
from backend.memory.consolidator import MemoryConsolidator
from backend.memory.models import Episode, Fact
from backend.perception.transport import ClientSample
from backend.security.action_log import log_action

logger = logging.getLogger("monika.loop")

CURIOSITY_SEEDS = [
    ("science_paradox", "необычный научный парадокс, явление природы или загадка космоса"),
    ("psychology_perception", "психология восприятия, особенности человеческой памяти или восприятия времени"),
    ("culture_history", "интересный исторический факт, необычное изобретение или архитектура"),
    ("story_worldbuilding", "сюжетные развилки, тропы в литературе или играх, моральный выбор персонажей"),
    ("creative_what_if", "мысленный эксперимент 'что если бы...' о технологиях будущего или устройстве мира"),
    ("everyday_observation", "уютное наблюдение о бытовых мелочах, кулинарии, природе или погоде"),
    ("music_sound_design", "звуки, настроение мелодий, ритм или атмосфера саундтреков"),
    ("games_mechanics", "геймдизайн, логистика в стратегиях или механики виртуальных миров"),
    ("warm_moment", "тёплое искреннее размышление о близости и доверии без шаблонных фраз"),
]

# Живые проактивные режимы, опирающиеся на реальные инструменты, дневник, память и телеметрию.
LIVE_PROACTIVE_MODES = [
    (
        "weather_atmosphere",
        "Сначала вызови `get_weather`, чтобы узнать реальную погоду за окном у игрока. "
        "Поделись уютной реакцией на настоящую погоду и при желании мягко подстрой погоду за окном Spaceroom через `mas_action`.",
    ),
    (
        "live_world_interest",
        "Сначала вызови `search_web` по одному из реальных интересов игрока из памяти (игры, технологии, фильмы, музыка или наука), "
        "найди свежий любопытный факт или новость и естественно поделись этим с любимым.",
    ),
    (
        "memory_and_diary",
        "Сначала вызови `read_diary` или `search_memory`, чтобы вспомнить одну из своих недавних заметок или прошлый разговор с игроком, "
        "и тепло продолжи эту мысль вживую, не упоминая названия инструментов.",
    ),
    (
        "date_and_reminders",
        "Сначала вызови `get_date_context` и `list_reminders`, чтобы опереться на реальный день недели, время суток, "
        "ближайшие памятные даты или активные дела/напоминания игрока (при желании смени музыку в комнате через `mas_action`).",
    ),
]

SCREEN_REACTION_MODE = (
    "screen_reaction",
    "В блоке телеметрии указано, чем игрок занят на ПК прямо сейчас. Отреагируй на это естественно и тепло "
    "(если приложение или игра незнакомы — сначала кратко проверь через `search_web`, чтобы говорить со знанием дела).",
)

TOOL_LIVE_LABELS: Dict[str, str] = {
    "search_web": "ищет что-то интересное в сети...",
    "fetch_url": "читает страницу по ссылке...",
    "get_weather": "смотрит погоду за окном...",
    "get_date_context": "сверяется с календарём...",
    "search_memory": "вспоминает прошлые разговоры...",
    "remember_fact": "запоминает важную деталь...",
    "read_diary": "листает свой дневник...",
    "write_note": "делает заметку для себя...",
    "read_note": "заглядывает в свои заметки...",
    "list_notes": "просматривает свои заметки...",
    "set_reminder": "записывает напоминание...",
    "list_reminders": "проверяет напоминания...",
    "complete_reminder": "отмечает выполненное дело...",
    "system_info": "смотрит, как там твой компьютер...",
    "request_screen_glance": "смотрит, что у тебя на экране...",
    "search_screen_memory": "вспоминает, что было на экране...",
    "ha_list_devices": "осматривает устройства в доме...",
    "ha_get_state": "проверяет датчик дома...",
    "ha_control_device": "переключает устройство дома...",
    "ha_activate_scene": "включает сценарий умного дома...",
    "ha_camera_snapshot": "заглядывает в камеру дома...",
    "capability_search": "ищет дополнительные возможности...",
    "capability_call": "выполняет действие шлюза...",
    "mas_action": "готовит кое-что в комнате...",
    "read_file": "просматривает файл...",
    "list_dir": "просматривает папку...",
}


class AgentLoop:
    """
    Координатор полного цикла обработки реплики Моники:
    1. Извлечение релевантных воспоминаний, Core Memory и Tier-0 дайджеста (dsh-automemory)
    2. Построение контекстного промпта с историей диалога
    3. Генерация ответа через LLM (DeepSeek V4 Flash / CLIProxy)
    4. Парсинг мульти-сегментной мимики MAS и действий ([action:kiss], [action:hug])
    5. Консолидация новых фактов, проверка замещений и сохранение эпизода в SQLite
    """

    def __init__(
        self,
        memory_store: MemoryStore,
        llm_client: LLMClient,
        expression_parser: Optional[ExpressionParser] = None,
        consolidator: Optional[MemoryConsolidator] = None,
        tool_registry: Optional[Any] = None,
        perception: Optional[Any] = None,
        mood_engine: Optional[Any] = None,
        reminders_store: Optional[Any] = None,
        idle_loop: Optional[Any] = None,
        vision_analyzer: Optional[Any] = None,
        voice_service: Optional[Any] = None,
        session_manager: Optional[Any] = None,
        smarthome_service: Optional[Any] = None,
        lorebook: Optional[WardrobeLorebook] = None,
        default_use_tools: bool = False,
    ):
        self.store = memory_store
        self.llm = llm_client
        self.parser = expression_parser or ExpressionParser()
        self.consolidator = consolidator or MemoryConsolidator(memory_store)
        # Tools are enabled when registry is injected and either requested or default_use_tools=True.
        self.tool_registry = tool_registry
        self.default_use_tools = bool(default_use_tools)
        # Optional telemetry / vision / autonomy / voice / lorebook providers.
        self.perception = perception
        self.mood_engine = mood_engine
        self.reminders_store = reminders_store
        self.idle_loop = idle_loop
        self.vision_analyzer = vision_analyzer
        self.voice_service = voice_service
        self.session_manager = session_manager
        self.smarthome_service = smarthome_service
        self.anti_repeat = ProactiveAntiRepeat()
        self.lorebook = lorebook or WardrobeLorebook()
        diary_dir = getattr(memory_store, "diary_dir", None)
        self.daily_life = SpaceroomDailyLife(cache_dir=diary_dir)
        self.compact = ConversationCompact()
        self.max_tool_steps = 3
        # How long shutdown waits for pending extraction before cancelling it.
        self.shutdown_timeout = 10.0
        # Background extraction must be observable and cancelled on shutdown.
        self._background_tasks: set = set()
        # Lightweight live activity status for client "Моника думает..." subtitle.
        self.live_status: Dict[str, Any] = {"busy": False, "label": ""}

    def _set_live_status(self, busy: bool, label: str = "") -> None:
        self.live_status = {"busy": bool(busy), "label": str(label or "")}

    def _system_context(self) -> str:
        """Telemetry block for the prompt; empty when perception is off."""
        if self.perception is None:
            return ""
        try:
            return self.perception.prompt_block()
        except Exception:
            logger.warning("Perception prompt block unavailable")
            return ""

    async def _build_system_context(self, *, consume_welcome_back: bool = False) -> str:
        """Assembles current local time, perception, opt-in vision, mood, due reminders, and welcome-back note."""
        blocks: List[str] = []

        try:
            from backend.tools.weather_and_date import get_date_context
            dc = get_date_context()
            blocks.append(
                "=== ТЕКУЩЕЕ ЛОКАЛЬНОЕ ВРЕМЯ ===\n"
                f"Сейчас {dc['date']} ({dc['weekday']}), {dc['time']} ({dc['time_of_day']}). Ориентируйся строго на это локальное время."
            )
        except Exception:
            pass

        perception_block = self._system_context()
        if perception_block:
            blocks.append(perception_block)

        session_block = ""
        if self.session_manager is not None:
            try:
                session_block = self.session_manager.prompt_block()
                if session_block:
                    blocks.append(session_block)
            except Exception:
                logger.warning("Session manager prompt block unavailable")

        if self.vision_analyzer is not None and "Наблюдения с экрана" not in session_block:
            try:
                vision_block = self.vision_analyzer.prompt_block()
                if vision_block:
                    blocks.append(vision_block)
            except Exception:
                logger.warning("Vision prompt block unavailable")

        if self.mood_engine is not None:
            try:
                mood_block = self.mood_engine.prompt_block()
                if mood_block:
                    blocks.append(mood_block)
            except Exception:
                logger.warning("Mood prompt block unavailable")

        if self.reminders_store is not None:
            try:
                reminders_block = await self.reminders_store.format_due_prompt_block()
                if reminders_block:
                    blocks.append(reminders_block)
            except Exception:
                logger.warning("Reminders prompt block unavailable")

        if self.smarthome_service is not None:
            try:
                sh_block = self.smarthome_service.prompt_block()
                if sh_block:
                    blocks.append(sh_block)
            except Exception:
                logger.warning("SmartHome prompt block unavailable")

        if consume_welcome_back and self.idle_loop is not None:
            try:
                welcome_note = self.idle_loop.consume_welcome_back()
                if welcome_note:
                    blocks.append(
                        "=== ТВОЯ НЕДАВНЯЯ МЫСЛЬ ПРИ ВОЗВРАЩЕНИИ ИГРОКА ===\n"
                        f"{welcome_note}"
                    )
            except Exception:
                logger.warning("Idle welcome-back note unavailable")

        return "\n\n".join(blocks)

    async def _generate(
        self,
        messages,
        temperature,
        use_tools,
        *,
        allowed_tools: Optional[Any] = None,
        max_steps: Optional[int] = None,
    ) -> Tuple[str, List[str], List[str]]:
        """Run a bounded tool loop, or a plain generation when tools are off.

        Returns `(raw_text, tools_used, queued_mas_actions)`.
        """
        if not use_tools or self.tool_registry is None:
            self._set_live_status(True, "подбирает слова...")
            outbound = filter_history_slop(project_screen_history(messages))
            text = await self.llm.generate(outbound, temperature=temperature)
            return text, [], []

        try:
            specs = (
                self.tool_registry.specs(allowed_names=allowed_tools)
                if allowed_tools is not None
                else self.tool_registry.specs()
            )
        except TypeError:
            specs = self.tool_registry.specs()

        steps_budget = max(1, int(max_steps if max_steps is not None else self.max_tool_steps))
        tools_used: List[str] = []
        queued_actions: List[str] = []
        conversation = filter_history_slop(project_screen_history(messages))

        self._set_live_status(True, "подбирает слова...")
        for step_idx in range(steps_budget):
            try:
                reply = await self.llm.generate_with_tools(
                    conversation, specs, temperature=temperature
                )
            except Exception as e:
                logger.warning("generate_with_tools failed: %s; falling back to plain generation", e)
                break

            calls = reply.get("tool_calls") or []
            if not calls:
                if reply.get("content"):
                    return reply["content"], tools_used, queued_actions
                break

            bounded_calls = calls[:3]
            conversation.append({
                "role": "assistant",
                "content": reply.get("content") or "",
                "tool_calls": bounded_calls,
            })
            for call in bounded_calls:
                name = (call.get("function") or {}).get("name", "")
                raw_args = (call.get("function") or {}).get("arguments") or "{}"
                try:
                    arguments = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                except ValueError:
                    arguments = None
                if not isinstance(arguments, dict):
                    result = {"error": "Некорректные аргументы инструмента"}
                else:
                    if name and name not in tools_used:
                        tools_used.append(name)
                    self._set_live_status(True, TOOL_LIVE_LABELS.get(name, "проверяет детали..."))
                    try:
                        result = await self.tool_registry.execute(name, arguments)
                        if name == "mas_action" and isinstance(result, dict) and result.get("queued") and result.get("action"):
                            queued_actions.append(str(result["action"]))
                        log_action(
                            "agent",
                            "agent.tool_step",
                            actor="monika",
                            details={"step": step_idx + 1, "tool": name, "ok": True},
                        )
                    except Exception as exc:
                        result = {"error": str(exc)}
                        log_action(
                            "agent",
                            "agent.tool_step",
                            status="error",
                            actor="monika",
                            details={"step": step_idx + 1, "tool": name, "error": type(exc).__name__},
                        )
                conversation.append({
                    "role": "tool",
                    "tool_call_id": call.get("id", ""),
                    "content": json.dumps(result, ensure_ascii=False)[:4000],
                })

        # Если инструменты выполнились, просим модель сформировать ответ на основе результатов
        if len(conversation) > len(messages):
            self._set_live_status(True, "формулирует ответ...")
            conversation.append({
                "role": "user",
                "content": "Сформулируй свой ответ от лица Моники на русском языке на основе полученных данных, начав с эмоции [e:код]. Не упоминай технические названия инструментов."
            })
            text = await self.llm.generate(conversation, temperature=temperature)
            return text, tools_used, queued_actions

        self._set_live_status(True, "формулирует ответ...")
        outbound = filter_history_slop(project_screen_history(messages))
        text = await self.llm.generate(outbound, temperature=temperature)
        return text, tools_used, queued_actions

    def _parse_turn_output(
        self,
        raw_response: str,
        structured_dialogue: bool = False,
    ) -> Tuple[List[Dict[str, Any]], str, List[str], str, str, List[Dict[str, str]], bool, Optional[str]]:
        """
        Единый разбор ответа модели: сегменты, текст, нормализованные действия, спрайт, эмоция, триггеры.
        """
        if structured_dialogue:
            segments, actions, triggers, topic_summary = self.parser.parse_structured_dialogue(
                raw_response, max_window_chars=155
            )
            for s in segments:
                if s.get("text"):
                    s["text"] = format_renpy_emphasis(s["text"], for_renpy=True)
            valid_parts = [s["text"] for s in segments if s.get("text")]
            clean_text = " ".join(valid_parts).strip() if valid_parts else ""
            expression_code = segments[0].get("expression", self.parser.default_sprite) if segments else self.parser.default_sprite
            cat_info = self.parser.code_to_emotion.get(expression_code, {"category": "smile"})
            emotion = str(cat_info.get("category", "smile"))
        else:
            topic_summary = self.parser.extract_topic(raw_response)
            segments, actions, triggers = self.parser.parse_segments(raw_response)
            clean_text, expression_code, emotion, _ = self.parser.parse(raw_response)

            # Синхронизируем clean_text из segments, чтобы текст в БД и на экране был идентичным
            if segments:
                valid_parts = [s["text"] for s in segments if s.get("text")]
                if valid_parts:
                    clean_text = " ".join(valid_parts).strip()
                first_expr = segments[0].get("expression")
                if first_expr:
                    expression_code = first_expr

        safe_actions = normalize_actions(actions)
        formatted_actions = [
            action["value"] if action["type"] == "affection"
            else ("%s:%s" % (action["type"], action["value"])
                  if action.get("value") else action["type"])
            for action in safe_actions
        ]
        await_input = self.parser.is_awaiting_input(triggers)

        return segments, clean_text, formatted_actions, expression_code, emotion, triggers, await_input, topic_summary

    async def _maybe_prefetch_voice(
        self,
        segments: List[Dict[str, Any]],
        context: Optional[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """Запускает пакетную предгенерацию озвучки для MAS-клиента, если голос включён."""
        if not self.voice_service or not segments:
            return segments
        ctx = context or {}
        if not bool(ctx.get("structured_dialogue", False)):
            return segments
        if ctx.get("voice_enabled") is False:
            return segments
        if getattr(self.voice_service, "silent_mode", False):
            return segments

        mode = ctx.get("tts_prefetch_mode")
        self._set_live_status(True, "подбирает голос...")
        try:
            await self.voice_service.start_batch_prefetch(
                segments=segments,
                mode=mode,
                status_callback=lambda lbl: self._set_live_status(True, lbl),
            )
        except Exception as exc:
            logger.warning("Batch TTS prefetch skipped due to error: %s", exc)
        return segments

    def _build_wardrobe_and_gift_context(
        self,
        context: Optional[Dict[str, Any]],
        user_message: str = "",
        time_of_day: str = "",
        memory_prefs: Optional[List[str]] = None,
        memory_taboos: Optional[List[str]] = None,
    ) -> str:
        """Формирует World-Info блоки гардероба, подарков и профиля близости из context."""
        ctx = context if isinstance(context, dict) else {}
        parts: List[str] = []
        mood_hint = ""
        if self.mood_engine is not None:
            try:
                ms = self.mood_engine.snapshot()
                if ms.get("arousal", 0.0) >= 0.45 or ms.get("effective_libido", 0.0) >= 0.65:
                    mood_hint = "intimate flirt romantic"
            except Exception:
                pass

        wardrobe = ctx.get("wardrobe")
        if isinstance(wardrobe, dict) and wardrobe:
            cooldown_ready = bool(ctx.get("wardrobe_cooldown_ready", True))
            trigger = ctx.get("wardrobe_trigger")
            weather = str(ctx.get("weather") or "")
            w_block = self.lorebook.format_wardrobe_context(
                wardrobe=wardrobe,
                user_message=user_message,
                weather=weather,
                time_of_day=time_of_day,
                mood=mood_hint,
                cooldown_ready=cooldown_ready,
                trigger=trigger,
            )
            if w_block:
                parts.append(w_block)

        intimacy_block = self.lorebook.format_intimacy_context(
            intimacy_profile=ctx.get("intimacy_profile"),
            memory_prefs=memory_prefs,
            memory_taboos=memory_taboos,
        )
        if intimacy_block:
            parts.append(intimacy_block)

        gift_event = ctx.get("gift_event")
        if isinstance(gift_event, dict) and gift_event.get("gifts"):
            g_block = self.lorebook.format_gift_context(gift_event)
            if g_block:
                parts.append(g_block)

        return "\n\n".join(parts)

    def _filter_wardrobe_actions(
        self,
        actions: List[str],
        context: Optional[Dict[str, Any]],
        user_message: str = "",
    ) -> List[str]:
        """Валидирует действия гардероба с учётом разблокированных ID, кулдауна и защиты promisering."""
        ctx = context or {}
        wardrobe = ctx.get("wardrobe") if isinstance(ctx.get("wardrobe"), dict) else None
        gift_event = ctx.get("gift_event") if isinstance(ctx.get("gift_event"), dict) else None

        # Явная просьба игрока переодеться или только что полученный подарок обходят кулдаун
        msg_low = (user_message or "").lower()
        explicit_request = any(
            kw in msg_low
            for kw in (
                "переоде", "одевай", "оден", "надень", "надевай", "сними", "снимай",
                "причёск", "прическ", "волос", "хвост", "косич",
                "одежд", "наряд", "гардероб", "образ", "костюм", "плать",
                "свитер", "толстов", "кофт", "рубаш", "юбк", "лент", "очки", "чокер", "аксессуар",
                "outfit", "clothes", "dress", "wear",
            )
        )
        has_gift = bool(gift_event and gift_event.get("gifts"))
        has_trigger = ctx.get("wardrobe_trigger") in ("daily_or_time_shift", "startup_entry")
        cooldown_ready = bool(ctx.get("wardrobe_cooldown_ready", True))
        autonomous_enabled = bool(ctx.get("autonomous_wardrobe", True))
        allow_autonomous = (autonomous_enabled and (cooldown_ready or has_trigger)) or explicit_request or has_gift

        extra_unlocked: Dict[str, set] = {"clothes": set(), "hair": set(), "acs": set()}
        if has_gift:
            for g in gift_event.get("gifts") or []:
                if isinstance(g, dict):
                    gk = str(g.get("kind") or "").lower()
                    sid = str(g.get("sprite_id") or "").strip().lower()
                    if gk in extra_unlocked and sid:
                        extra_unlocked[gk].add(sid)

        filtered = self.lorebook.validate_wardrobe_actions(
            actions=actions,
            wardrobe=wardrobe,
            allow_autonomous=allow_autonomous,
            extra_unlocked=extra_unlocked,
        )
        if actions and len(filtered) < len(actions):
            logger.info(
                "Wardrobe actions filtered: raw=%s -> kept=%s (allow_autonomous=%s, cooldown_ready=%s, explicit=%s, has_gift=%s)",
                actions, filtered, allow_autonomous, cooldown_ready, explicit_request, has_gift,
            )
        return filtered

    async def _record_gift_memories(
        self,
        context: Optional[Dict[str, Any]],
        player_name: str,
    ) -> None:
        """Автоматически фиксирует подаренные игроком вещи в долговременной памяти."""
        if not isinstance(context, dict):
            return
        gift_event = context.get("gift_event")
        if not isinstance(gift_event, dict):
            return
        gifts = gift_event.get("gifts") or []
        if not isinstance(gifts, list):
            return
        for g in gifts:
            if not isinstance(g, dict):
                continue
            gname = str(g.get("display_name") or g.get("gift_name") or g.get("id") or "").strip()
            if not gname:
                continue
            try:
                await self.store.remember_fact(
                    Fact(
                        content=f"{player_name} подарил Монике: {gname}",
                        category="gift",
                        importance=0.8,
                    )
                )
            except Exception as exc:
                logger.warning("Failed to persist gift fact '%s': %s", gname, exc)


    def _schedule_consolidation(self, **kwargs) -> None:
        task = asyncio.create_task(self._consolidate(**kwargs))
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    async def _consolidate(self, **kwargs) -> None:
        started = time.perf_counter()
        try:
            fact_ids = await self.consolidator.process_turn(**kwargs)
            log_action(
                "memory",
                "memory.consolidation.done",
                actor="monika",
                duration_ms=(time.perf_counter() - started) * 1000.0,
                details={"facts_saved": len(fact_ids or [])},
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log_action(
                "memory",
                "memory.consolidation.error",
                status="error",
                actor="monika",
                duration_ms=(time.perf_counter() - started) * 1000.0,
                details={"error": type(exc).__name__},
            )
            logger.exception("Background memory consolidation failed")

    async def shutdown(self) -> None:
        """Wait briefly for pending extraction so facts are not lost on exit."""
        if not self._background_tasks:
            return
        pending = list(self._background_tasks)
        try:
            await asyncio.wait_for(
                asyncio.gather(*pending, return_exceptions=True),
                timeout=self.shutdown_timeout,
            )
        except asyncio.TimeoutError:
            logger.warning("Memory consolidation did not finish before shutdown")
            for task in pending:
                task.cancel()

    async def _load_monika_dynamic_likes(self) -> List[str]:
        """Подтягивает динамические вкусы и открытия самой Моники из памяти."""
        try:
            items = await self.store.recall_facts(query="Моника любит нравится предпочтение", limit=6)
            likes: List[str] = []
            for it in items or []:
                fact = getattr(it, "fact", None)
                if fact is None:
                    continue
                if getattr(fact, "category", "") == "monika_preference":
                    likes.append(str(fact.content))
            return likes
        except Exception:
            return []

    async def _maybe_record_auto_agenda(self, user_message: str) -> None:
        """
        Тихий фоновый Auto-Agenda экстрактор (по мотивам girl-agent agenda.ts):
        если игрок упомянул будущее важное событие без слова 'напомни', сохраняет заметку в ReminderStore.
        """
        if self.reminders_store is None or not user_message:
            return
        low = user_message.lower()
        time_markers = ("завтра", "послезавтра", "в пятниц", "в понедельник", "на следующей неделе", "через пару дней")
        event_markers = ("экзамен", "защит", "собеседован", "поездк", "дедлайн", "встреч", "врач", "соревнован", "выступлен")
        if any(tm in low for tm in time_markers) and any(em in low for em in event_markers):
            try:
                from datetime import datetime, timedelta, timezone
                due_at = (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat()
                title = f"[Agenda] Спросить, как прошло: {user_message.strip()[:120]}"
                if hasattr(self.reminders_store, "create_reminder"):
                    await self.reminders_store.create_reminder(title=title, due_at=due_at)
                elif hasattr(self.reminders_store, "add_reminder"):
                    await self.reminders_store.add_reminder(title=title, due_at=due_at)
            except Exception as exc:
                logger.debug("Auto-agenda capture skipped: %s", exc)

    async def handle_message(
        self,
        message: str,
        player_name: Optional[str] = None,
        affection: Optional[float] = None,
        location: str = "spaceroom",
        context: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Основной метод обработки входящей реплики игрока.
        """
        started = time.perf_counter()
        self._set_live_status(True, "вспоминает прошлые разговоры...")
        try:
            log_action(
                "agent",
                "agent.chat.start",
                actor="player",
                details={
                    "location": location,
                    "message_len": len(message or ""),
                    "use_tools": bool((context or {}).get("use_tools")),
                    "has_telemetry": bool((context or {}).get("client_telemetry")),
                },
            )
            # Если клиент передал телеметрию активного окна, обновляем сервис восприятия
            if context and context.get("client_telemetry") and self.perception is not None:
                try:
                    sample = ClientSample.model_validate(context["client_telemetry"])
                    await self.perception.accept_snapshot(sample.model_dump())
                except Exception:
                    # Validation errors may contain private window titles; do not log payloads.
                    logger.warning("Client telemetry snapshot rejected")

            # Отмечаем активность игрока в IdleLoop, анти-повторе и гейте догадок
            self.anti_repeat.record_user_engagement()
            if self.perception is not None and hasattr(self.perception, "guess_gate"):
                try:
                    self.perception.guess_gate.reset_on_user_turn()
                except Exception:
                    pass
            if self.idle_loop is not None:
                try:
                    self.idle_loop.record_activity()
                except Exception:
                    logger.warning("Failed to record activity in IdleLoop")

            # 1. Запрос Tier-0 дайджеста (постоянная память и правила), фактов и истории
            tier0_digest = await self.store.get_tier0_digest(max_tokens=800)
            relevant_facts = await self.store.recall_facts(query=message, limit=4)
            recent_episodes = await self.store.get_recent_episodes(limit=24)
            core_memory = await self.store.get_core_memory()
            monika_likes = await self._load_monika_dynamic_likes()
            compact_summary = self.compact.get_summary_and_schedule(recent_episodes, llm_client=self.llm)
            daily_life_line = self.daily_life.format_context_line()
            # Missing metadata is not a reset; explicit zero remains meaningful.
            if player_name is None:
                player_name = core_memory.player_name
            if affection is None:
                affection = core_memory.affection_level

            # Синхронизируем геолокацию из настроек клиента MAS (persistent.mas_geolocation) в CoreMemory
            if context and context.get("geolocation"):
                geo_val = str(context["geolocation"]).strip()[:80]
                if geo_val and core_memory.active_player_preferences.get("geolocation") != geo_val:
                    core_memory.active_player_preferences["geolocation"] = geo_val
                    try:
                        await self.store.update_core_memory(core_memory)
                    except Exception:
                        logger.warning("Failed to persist client geolocation to core memory")

            # Обновляем динамическое настроение Моники по сообщению, времени суток и телеметрии
            if self.mood_engine is not None:
                try:
                    if isinstance(context, dict) and isinstance(context.get("intimacy_profile"), dict):
                        self.mood_engine.sync_from_intimacy_profile(context["intimacy_profile"])
                    self.mood_engine.update_from_interaction(
                        message,
                        affection=affection,
                        perception=self.perception,
                    )
                except Exception:
                    logger.warning("MoodEngine update failed")

            # Подтягиваем сохранённые в памяти предпочтения и табу близости (если есть)
            mem_intimacy_prefs: List[str] = []
            mem_intimacy_taboos: List[str] = []
            try:
                if hasattr(self.store, "list_facts"):
                    for f in await self.store.list_facts(category="intimacy_pref", limit=10):
                        if f.content:
                            mem_intimacy_prefs.append(f.content)
                    for f in await self.store.list_facts(category="intimacy_taboo", limit=10):
                        if f.content:
                            mem_intimacy_taboos.append(f.content)
            except Exception:
                pass

            # 2. Формирование промпта
            self._set_live_status(True, "собирает контекст комнаты...")
            use_tools = (
                bool(context["use_tools"])
                if (context is not None and "use_tools" in context)
                else bool(self.default_use_tools)
            )
            structured_dialogue = bool((context or {}).get("structured_dialogue", False))
            sprite_palette_block = self.parser.build_curated_palette_prompt() if structured_dialogue else ""
            system_context = await self._build_system_context(consume_welcome_back=True)
            try:
                import datetime as _dt
                _h = _dt.datetime.now().hour
                _tod = "утро" if 5 <= _h < 12 else ("день" if 12 <= _h < 17 else ("вечер" if 17 <= _h < 23 else "ночь"))
            except Exception:
                _tod = ""
            wg_context = self._build_wardrobe_and_gift_context(
                context,
                user_message=message,
                time_of_day=_tod,
                memory_prefs=mem_intimacy_prefs,
                memory_taboos=mem_intimacy_taboos,
            )
            if wg_context:
                system_context = (system_context + "\n\n" + wg_context).strip() if system_context else wg_context
            prompt_messages = format_monika_prompt(
                player_name=player_name,
                affection=affection,
                core_memory=core_memory,
                relevant_facts=relevant_facts,
                history=recent_episodes,
                tier0_digest=tier0_digest,
                system_context=system_context,
                tools_enabled=(use_tools and self.tool_registry is not None),
                structured_dialogue=structured_dialogue,
                sprite_palette_block=sprite_palette_block,
                native_history=(context or {}).get("native_history"),
                compact_summary=compact_summary,
                daily_life_line=daily_life_line,
                monika_likes=monika_likes,
            )
            prompt_messages.append({"role": "user", "content": message})

            # 3. Вызов LLM (инструменты — по флагу или default_use_tools)
            raw_response, tools_used, tool_actions = await self._generate(prompt_messages, 0.85, use_tools)

            # 4. Единый парсинг ответа и нормализация действий
            segments, clean_text, actions, expression_code, emotion, triggers, await_input, _ = self._parse_turn_output(
                raw_response, structured_dialogue=structured_dialogue
            )
            for ta in tool_actions:
                if ta not in actions:
                    actions.append(ta)
            actions = self._filter_wardrobe_actions(actions, context, user_message=message)
            if self.mood_engine is not None and any(a in ("sexting_done", "nsfw_climax") for a in actions):
                try:
                    self.mood_engine.record_climax()
                except Exception:
                    pass

            # 4.3. Запись фактов о подаренных вещах и Auto-Agenda будущих событий игрока
            await self._record_gift_memories(context, player_name)
            await self._maybe_record_auto_agenda(message)

            # 4.5. Пакетная предгенерация озвучки для MAS-окон (если голос включён)
            segments = await self._maybe_prefetch_voice(segments, context)

            # 5. Сохранение эпизода (только если это не техническое сообщение об ошибке связи)
            episode_id = str(uuid.uuid4())
            if "небольшие помехи в канале связи" not in clean_text:
                self._set_live_status(True, "записывает в дневник...")
                summary = f"Диалог: {message[:40]}..." if len(message) > 40 else f"Диалог: {message}"
                episode = Episode(
                    id=episode_id,
                    summary=summary,
                    user_input_raw=message,
                    agent_response_raw=clean_text,
                    emotion=emotion,
                    mas_expression=expression_code,
                    location=location,
                    metadata={
                        "triggers": triggers,
                        "actions": actions,
                        "segments": segments[:20],
                        "raw_response": (raw_response or "")[:2500],
                        "raw_length": len(raw_response),
                    }
                )
                episode_id = await self.store.record_episode(episode)

                # 6. Extraction runs after the reply was committed and is not awaited,
                # so a second LLM round-trip never delays the player's answer.
                self._schedule_consolidation(
                    user_message=message,
                    monika_reply=clean_text,
                    player_name=player_name,
                    affection=affection,
                    llm_client=self.llm,
                )

            log_action(
                "agent",
                "agent.chat.done",
                actor="monika",
                duration_ms=(time.perf_counter() - started) * 1000.0,
                details={
                    "location": location,
                    "expression": expression_code,
                    "emotion": emotion,
                    "segments_count": len(segments),
                    "actions": actions,
                    "tools_used": tools_used,
                    "await_input": await_input,
                    "response_len": len(clean_text),
                    "message_id": episode_id,
                },
            )

            return {
                "response": clean_text,
                "expression": expression_code,
                "segments": segments,
                "actions": actions,
                "tools_used": tools_used,
                "emotion": emotion,
                "triggers": triggers,
                "await_input": await_input,
                "message_id": episode_id,
                "raw_response": raw_response
            }
        finally:
            self._set_live_status(False, "")

    async def generate_proactive_thought(
        self,
        player_name: Optional[str] = None,
        affection: Optional[float] = None,
        location: str = "spaceroom",
        context: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Генерирует проактивную реплику Моники, когда за столом долго длится тишина.
        Модель сама придумывает тему и реплику по памяти, истории и времени суток.
        """
        self._set_live_status(True, "задумалась...")
        try:
            return await self._generate_proactive_thought_impl(
                player_name=player_name,
                affection=affection,
                location=location,
                context=context,
            )
        finally:
            self._set_live_status(False, "")

    async def _generate_proactive_thought_impl(
        self,
        player_name: Optional[str] = None,
        affection: Optional[float] = None,
        location: str = "spaceroom",
        context: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        import datetime

        started = time.perf_counter()
        log_action(
            "agent",
            "agent.proactive.start",
            actor="monika",
            details={"location": location, "has_telemetry": bool((context or {}).get("client_telemetry"))},
        )

        # Если клиент передал телеметрию активного окна, обновляем сервис восприятия
        if context and context.get("client_telemetry") and self.perception is not None:
            try:
                sample = ClientSample.model_validate(context["client_telemetry"])
                await self.perception.accept_snapshot(sample.model_dump())
            except Exception:
                # Validation errors may contain private window titles; do not log payloads.
                logger.warning("Client telemetry snapshot rejected")

        # 1. Извлекаем постоянную память Tier-0, историю эпизодов и прошлые темы
        user_engaged_before = self.anti_repeat.last_user_engagement_mono
        tier0_digest = await self.store.get_tier0_digest(max_tokens=800)
        recent_episodes = await self.store.get_recent_episodes(limit=20)
        core_memory = await self.store.get_core_memory()
        past_topics = await self.store.get_recent_proactive_topics(limit=40)
        self.anti_repeat.seed_from_past_topics(past_topics)
        filtered_past_topics = filter_proactive_topics_for_prompt(past_topics)

        # Выбираем живой проактивный вектор: при включённых инструментах ~80% ходов
        # опираются на реальный мир (погода, поиск, память/дневник, даты/напоминания, экран ПК),
        # и лишь ~20% — на классические абстрактные темы CURIOSITY_SEEDS.
        proactive_use_tools = (
            bool(context["use_tools"])
            if (context is not None and "use_tools" in context)
            else bool(self.default_use_tools)
        )
        system_context = await self._build_system_context(consume_welcome_back=True)
        has_live_screen = bool(
            system_context
            and (
                ("ЧЕМ ЗАНЯТ ИГРОК СЕЙЧАС" in system_context and "Активное окно:" in system_context)
                or ("СЕССИЯ АКТИВНОСТИ ИГРОКА" in system_context)
            )
        )
        ha_event = None
        if self.smarthome_service is not None and hasattr(self.smarthome_service, "event_router"):
            try:
                ha_event = self.smarthome_service.event_router.consume_mas_event()
            except Exception:
                ha_event = None

        session_hint = None
        if self.session_manager is not None:
            try:
                session_hint = self.session_manager.peek_proactive_hint()
            except Exception:
                session_hint = None
        recent_seeds = {t.get("seed_category") for t in past_topics[-4:] if t.get("seed_category")}
        if ha_event is not None:
            chosen_seed_cat = "smarthome_event"
            chosen_seed_hint = (
                f"Только что дома произошло значимое событие: {ha_event.get('spoken_hint') or ha_event.get('summary')}. "
                "Тепло и естественно прокомментируй это игроку (если уместно, проверь состояние устройства)."
            )
        elif session_hint and has_live_screen and proactive_use_tools and self.tool_registry is not None and random.random() < 0.65:
            chosen_seed_cat, chosen_seed_hint = (
                SCREEN_REACTION_MODE[0],
                f"{SCREEN_REACTION_MODE[1]} (Накопленный контекст: {session_hint})",
            )
        elif proactive_use_tools and self.tool_registry is not None and random.random() < 0.80:
            live_pool = list(LIVE_PROACTIVE_MODES)
            if has_live_screen:
                live_pool.append(SCREEN_REACTION_MODE)
                live_pool.append(SCREEN_REACTION_MODE)
            available_live = [m for m in live_pool if m[0] not in recent_seeds] or live_pool
            chosen_seed_cat, chosen_seed_hint = random.choice(available_live)
        else:
            available_seeds = [s for s in CURIOSITY_SEEDS if s[0] not in recent_seeds] or CURIOSITY_SEEDS
            chosen_seed_cat, chosen_seed_hint = random.choice(available_seeds)

        # Ортогональный тон проактивности (N.E.K.O.): terse в играх, concise в работе, witty в браузере
        if self.perception is not None and hasattr(self.perception, "dwell_tracker"):
            try:
                tone = self.perception.dwell_tracker.snapshot().get("tone", "warm")
                if tone == "terse":
                    chosen_seed_hint += " [Тон: максимально коротко и не отвлекая от игры, 1-2 фразы]"
                elif tone == "concise":
                    chosen_seed_hint += " [Тон: лаконично и бережно к концентрации игрока]"
                elif tone == "witty":
                    chosen_seed_hint += " [Тон: лёгкий, игривый комментарий к увиденному]"
            except Exception:
                pass

        # ~33% вопросов к игроку, ~67% спокойных наблюдений вслух
        ask_mode = (random.random() < 0.33)

        association_context = " ".join(
            (ep.user_input_raw or "") + " " + (ep.agent_response_raw or "")
            for ep in recent_episodes[-3:]
        ).strip()
        relevant_facts = await self.store.recall_facts(
            query=association_context or " ".join(core_memory.active_player_preferences.values()) or "интересы игрока",
            limit=4,
        )

        if player_name is None:
            player_name = core_memory.player_name
        if affection is None:
            affection = core_memory.affection_level

        # 3. Определяем время суток
        now = datetime.datetime.now()
        hour = now.hour
        if 5 <= hour < 12:
            time_of_day = "утро"
        elif 12 <= hour < 17:
            time_of_day = "день"
        elif 17 <= hour < 23:
            time_of_day = "вечер"
        else:
            time_of_day = "ночь"

        # 4. Формируем промпт с Tier-0 дайджестом и анти-повтором
        structured_dialogue = bool((context or {}).get("structured_dialogue", False))
        sprite_palette_block = self.parser.build_curated_palette_prompt() if structured_dialogue else ""
        wg_context = self._build_wardrobe_and_gift_context(context, user_message="", time_of_day=time_of_day)
        if wg_context:
            system_context = (system_context + "\n\n" + wg_context).strip() if system_context else wg_context
        prompt_messages = format_proactive_prompt(
            player_name=player_name,
            affection=affection,
            core_memory=core_memory,
            relevant_facts=relevant_facts,
            history=recent_episodes,
            time_of_day=time_of_day,
            tier0_digest=tier0_digest,
            system_context=system_context,
            past_topics=filtered_past_topics,
            seed_hint=chosen_seed_hint,
            ask_mode=ask_mode,
            tools_enabled=(proactive_use_tools and self.tool_registry is not None),
            structured_dialogue=structured_dialogue,
            sprite_palette_block=sprite_palette_block,
        )

        # 5. Вызываем LLM (в проактивности ограниченный бюджет до 2 шагов безопасных тулзов)
        from backend.agent.tools_registry import PROACTIVE_TOOL_NAMES

        proactive_allowed = set(PROACTIVE_TOOL_NAMES)
        if self.smarthome_service is not None and getattr(self.smarthome_service, "enabled", False):
            proactive_allowed.update({"ha_list_devices", "ha_get_state"})

        raw_response, tools_used, tool_actions = await self._generate(
            prompt_messages,
            0.92,
            proactive_use_tools,
            allowed_tools=proactive_allowed,
            max_steps=2,
        )

        # 6. Единый парсинг ответа, BM25 Anti-Repeat проверка и нормализация действий
        segments, clean_text, actions, expression_code, emotion, triggers, await_input, topic_summary = self._parse_turn_output(
            raw_response, structured_dialogue=structured_dialogue
        )
        rep_check = self.anti_repeat.score_draft(clean_text)
        if rep_check.get("action") in ("regen", "drop") and rep_check.get("avoid_terms"):
            retry_msgs = list(prompt_messages) + [{
                "role": "user",
                "content": (
                    "Переформулируй свою мысль под совершенно другим углом и избегай этих слов: "
                    + ", ".join(rep_check["avoid_terms"][:6])
                ),
            }]
            alt_raw, alt_tools, alt_actions = await self._generate(
                retry_msgs,
                0.98,
                False,
            )
            alt_parsed = self._parse_turn_output(alt_raw, structured_dialogue=structured_dialogue)
            if alt_parsed[1] and "небольшие помехи" not in alt_parsed[1]:
                alt_score = self.anti_repeat.score_draft(alt_parsed[1])
                if alt_score.get("score", 99.0) <= rep_check.get("score", 0.0):
                    raw_response = alt_raw
                    segments, clean_text, actions, expression_code, emotion, triggers, await_input, topic_summary = alt_parsed
                    tool_actions.extend(alt_actions)
                    rep_check = alt_score

        preempted = (self.anti_repeat.last_user_engagement_mono != user_engaged_before)
        if session_hint and chosen_seed_cat == SCREEN_REACTION_MODE[0] and self.session_manager is not None:
            try:
                self.session_manager.mark_proactive_spoken()
            except Exception:
                pass
        if clean_text and "небольшие помехи в канале связи" not in clean_text:
            self.anti_repeat.record_output(clean_text)
        for ta in tool_actions:
            if ta not in actions:
                actions.append(ta)
        actions = self._filter_wardrobe_actions(actions, context, user_message="")

        # 6.5. Пакетная предгенерация озвучки для MAS-окон (если голос включён)
        segments = await self._maybe_prefetch_voice(segments, context)

        # 7. Сохраняем тему в долгосрочный журнал и эпизод в память
        episode_id = str(uuid.uuid4())
        if "небольшие помехи в канале связи" not in clean_text:
            await self.store.record_proactive_topic(
                seed_category=chosen_seed_cat,
                topic_summary=topic_summary or clean_text[:80],
                response_preview=clean_text[:160],
                await_input=await_input,
            )
            summary = f"Проактивная мысль: {clean_text[:40]}..." if len(clean_text) > 40 else f"Проактивная мысль: {clean_text}"
            episode = Episode(
                id=episode_id,
                summary=summary,
                user_input_raw="[Игрок молчит за столом]",
                agent_response_raw=clean_text,
                emotion=emotion,
                mas_expression=expression_code,
                location=location,
                metadata={
                    "proactive": True,
                    "topic": topic_summary,
                    "seed": chosen_seed_cat,
                    "triggers": triggers,
                    "actions": actions,
                    "segments": segments[:20],
                    "raw_response": (raw_response or "")[:2500],
                    "raw_length": len(raw_response),
                }
            )
            episode_id = await self.store.record_episode(episode)

        log_action(
            "agent",
            "agent.proactive.done",
            actor="monika",
            duration_ms=(time.perf_counter() - started) * 1000.0,
            details={
                "seed": chosen_seed_cat,
                "topic": topic_summary,
                "expression": expression_code,
                "emotion": emotion,
                "actions": actions,
                "tools_used": tools_used,
                "await_input": await_input,
                "response_len": len(clean_text),
            },
        )

        return {
            "response": clean_text,
            "expression": expression_code,
            "segments": segments,
            "actions": actions,
            "tools_used": tools_used,
            "emotion": emotion,
            "triggers": triggers,
            "await_input": await_input,
            "message_id": episode_id,
            "raw_response": raw_response
        }
