"""FastAPI-сервер Monika AI Agent.

Запуск: `python backend/main.py` или `python -m backend.main`.
При запуске файлом Python кладёт в sys.path каталог backend/, а не корень
проекта, поэтому пакет `backend.*` не находился — добавлен явный bootstrap.
"""
import os
import sys

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import hmac
import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse

from backend.agent.expression_parser import ExpressionParser
from backend.agent.idempotency import RequestDeduplicator
from backend.agent.idle_loop import IdleLoop, idle_router
from backend.agent.llm_client import LLMClient
from backend.agent.loop import AgentLoop
from backend.agent.mood_engine import MoodEngine, mood_router
from backend.agent.tools_registry import ToolRegistry
from backend.api import (
    AppRuntime,
    ChatRequest,
    ChatResponse,
    ImportMasRequest,
    OFFLINE_CITIES_COORDINATES,
    PUBLIC_PATHS,
    SynthesizeVoiceRequest,
    UserQuizSubmitRequest,
    api_credentials_valid,
    chat_router,
    geocode_location,
    maica_router,
    memory_router,
    paired_telemetry_context,
    resolve_cors_origins,
)
from backend.bridges import TelegramBridge, telegram_router
from backend.config import config
from backend.dashboard import dashboard_router, render_dashboard_html
from backend.memory.consolidator import MemoryConsolidator
from backend.memory.reminders import ReminderStore, reminders_router
from backend.memory.sqlite_store import SQLiteMemoryStore
from backend.perception.service import PerceptionService
from backend.perception.sessions import create_session_manager
from backend.perception.transport import telemetry_router
from backend.perception.vision import VisionAnalyzer, vision_router
from backend.security.action_log import (
    action_log_router,
    log_action,
    run_api_token_and_action_middleware,
)
from backend.security.guard import default_guard
from backend.smarthome import create_smarthome_service, smarthome_router
from backend.voice import VoiceService, voice_router

logger = logging.getLogger("monika.server")
start_time = time.time()

memory_store = SQLiteMemoryStore(db_path=str(config.memory.get_resolved_db_path()), diary_dir=str(config.memory.get_resolved_diary_dir()))
llm_client = LLMClient(config)
expression_parser = ExpressionParser()
consolidator = MemoryConsolidator(memory_store)
voice_service = VoiceService.from_config(config)
vision_analyzer = VisionAnalyzer.from_config(config)
mood_engine = MoodEngine(state_path="backend/data/mood_state.json")

perception_service = session_manager = reminders_store = idle_loop = telegram_bridge = smarthome_service = None

agent_loop = AgentLoop(
    memory_store=memory_store, llm_client=llm_client, expression_parser=expression_parser, consolidator=consolidator,
    tool_registry=ToolRegistry(
        default_guard(), config.memory.get_resolved_diary_dir() / "notes", memory_store=memory_store,
        perception_provider=lambda: perception_service, diary_dir=config.memory.get_resolved_diary_dir(),
        vision_provider=lambda: vision_analyzer, smarthome_provider=lambda: smarthome_service,
    ),
    mood_engine=mood_engine, vision_analyzer=vision_analyzer, voice_service=voice_service, default_use_tools=True,
)
request_deduplicator = RequestDeduplicator()

# Динамический прокси состояния: подмены модульных атрибутов в тестах видны всем роутерам
runtime = AppRuntime(sys.modules[__name__])


@asynccontextmanager
async def lifespan(app: FastAPI):
    global perception_service, session_manager, reminders_store, idle_loop, telegram_bridge, smarthome_service
    created_reminders = created_idle = created_telegram = created_smarthome = False

    await memory_store.initialize()
    try:
        from backend.memory.mas_importer import import_mas_memories, get_default_json_path
        json_path = get_default_json_path()
        if json_path.exists():
            core = await memory_store.get_core_memory()
            if core.affection_level < 1000.0 or not core.key_relationship_facts:
                logger.info("Found mas_imported_memories.json with uninitialized CoreMemory. Auto-importing...")
                await import_mas_memories(memory_store, json_path=json_path)
    except Exception as e:
        logger.warning("Auto-import of MAS memories failed/skipped: %s", e)

    active_db_path = getattr(memory_store, "db_path", None) or str(config.memory.get_resolved_db_path())
    active_diary_dir = getattr(memory_store, "diary_dir", None) or config.memory.get_resolved_diary_dir()

    if reminders_store is None:
        reminders_store = ReminderStore(db_path=str(active_db_path))
        await reminders_store.initialize()
        created_reminders = True

    agent_loop.mood_engine = mood_engine
    agent_loop.vision_analyzer = vision_analyzer
    agent_loop.voice_service = voice_service
    agent_loop.reminders_store = reminders_store
    if isinstance(getattr(agent_loop, "tool_registry", None), ToolRegistry):
        agent_loop.tool_registry.reminder_store = reminders_store
        agent_loop.tool_registry.vision_provider = lambda: vision_analyzer
        agent_loop.tool_registry.smarthome_provider = lambda: smarthome_service

    if session_manager is None:
        session_manager = create_session_manager(memory_store, active_diary_dir, vision_analyzer, config)
    agent_loop.session_manager = session_manager

    if config.perception.enabled:
        perception_service = PerceptionService(
            store=memory_store, heartbeat_seconds=config.perception.heartbeat_seconds,
            keep_days=config.perception.keep_days, source_mode=config.perception.source_mode,
            stale_seconds=config.perception.stale_seconds, session_manager=session_manager,
        )
        agent_loop.perception = perception_service
        await perception_service.start()
        logger.info(
            "Perception started (heartbeat=%ss, screenshots=%s)",
            config.perception.heartbeat_seconds,
            config.perception.allow_screenshots,
        )

    if idle_loop is None:
        idle_loop = IdleLoop(
            memory_store=memory_store, llm_client=llm_client, diary_dir=active_diary_dir,
            enabled=config.autonomy.idle_enabled, idle_interval_seconds=config.autonomy.idle_interval_seconds,
            min_idle_seconds=config.autonomy.min_idle_seconds, mood_engine=mood_engine,
            tool_registry=agent_loop.tool_registry,
        )
        created_idle = True
        if config.autonomy.idle_enabled:
            await idle_loop.start()
    agent_loop.idle_loop = idle_loop

    if telegram_bridge is None:
        telegram_bridge = TelegramBridge(
            agent_loop=agent_loop, memory_store=memory_store, mood_engine=mood_engine,
            reminder_store=reminders_store, voice_service=voice_service, llm_client=llm_client,
            smarthome_service=smarthome_service, diary_dir=active_diary_dir,
            poll_timeout=config.autonomy.telegram_poll_timeout,
            reminder_check_interval=config.autonomy.reminder_check_interval_seconds,
        )
        created_telegram = True
        if config.autonomy.telegram_enabled:
            await telegram_bridge.start()

    if smarthome_service is None:
        smarthome_service = create_smarthome_service(
            config, vision_analyzer=vision_analyzer, voice_service=voice_service,
            perception_provider=lambda: perception_service,
            telegram_provider=lambda: telegram_bridge, agent_provider=lambda: agent_loop,
        )
        created_smarthome = True
        await smarthome_service.start()
    agent_loop.smarthome_service = smarthome_service
    if telegram_bridge is not None:
        telegram_bridge.smarthome_service = smarthome_service

    log_action("lifecycle", "server.startup", actor="system", details={
        "provider": llm_client.default_provider, "model": llm_client.active_model(),
        "perception_enabled": config.perception.enabled, "idle_enabled": config.autonomy.idle_enabled,
        "telegram_enabled": config.autonomy.telegram_enabled, "allow_screenshots": config.perception.allow_screenshots,
    })

    yield

    log_action("lifecycle", "server.shutdown", actor="system")
    try:
        if telegram_bridge is not None and created_telegram:
            await telegram_bridge.stop()
            telegram_bridge = None
        if idle_loop is not None and created_idle:
            await idle_loop.stop()
            idle_loop = None
            agent_loop.idle_loop = None
        if perception_service is not None:
            await perception_service.stop()
            perception_service = None
            agent_loop.perception = None
        if session_manager is not None:
            await session_manager.flush_ended_sessions(force_all=True)
            session_manager = None
            agent_loop.session_manager = None
        if smarthome_service is not None and created_smarthome:
            await smarthome_service.stop()
            smarthome_service = None
            agent_loop.smarthome_service = None
        await agent_loop.shutdown()
    finally:
        if reminders_store is not None and created_reminders:
            if isinstance(getattr(agent_loop, "tool_registry", None), ToolRegistry):
                agent_loop.tool_registry.reminder_store = None
            agent_loop.reminders_store = None
            await reminders_store.close()
            reminders_store = None
        await memory_store.close()


app = FastAPI(
    title="Monika AI Agent Backend",
    description="High-performance backend for Monika After Story (MAS)",
    version="0.2.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=resolve_cors_origins(),
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

_PUBLIC_PATHS = PUBLIC_PATHS


@app.middleware("http")
async def api_token_guard(request: Request, call_next):
    return await run_api_token_and_action_middleware(
        request,
        call_next,
        public_paths=_PUBLIC_PATHS,
        credentials_validator=api_credentials_valid,
    )


# Регистрация модульных роутеров
app.include_router(action_log_router())
app.include_router(telemetry_router(lambda: perception_service, vision_provider=lambda: vision_analyzer))
app.include_router(vision_router(lambda: vision_analyzer))
app.include_router(voice_router(lambda: voice_service, include_legacy_alias=True, agent_provider=lambda: agent_loop))
app.include_router(mood_router(lambda: mood_engine))
app.include_router(reminders_router(lambda: reminders_store))
app.include_router(idle_router(lambda: idle_loop))
app.include_router(telegram_router(lambda: telegram_bridge))
app.include_router(smarthome_router(lambda: smarthome_service))
app.include_router(dashboard_router(lambda: runtime))
app.include_router(chat_router(runtime))
app.include_router(maica_router(runtime))
app.include_router(memory_router(runtime))


async def dashboard():
    """Модульный хелпер рендера Dashboard (обратная совместимость для тестов)."""
    html_content = await render_dashboard_html(
        memory_store=runtime.memory_store,
        llm_client=runtime.llm_client,
        config=runtime.config,
        perception_service=runtime.perception_service,
        voice_service=runtime.voice_service,
        idle_loop=runtime.idle_loop,
        mood_engine=runtime.mood_engine,
        reminders_store=runtime.reminders_store,
        telegram_bridge=runtime.telegram_bridge,
    )
    return HTMLResponse(content=html_content)


def run_server() -> None:
    """Запуск uvicorn с параметрами из config.yaml."""
    import uvicorn

    uvicorn.run(
        "backend.main:app",
        host=config.server.host,
        port=config.server.port,
        log_level="debug" if config.server.debug else "info",
    )


if __name__ == "__main__":
    run_server()
