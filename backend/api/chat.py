"""Core HTTP endpoints: health, tools, chat, proactive thoughts, topics."""
import logging
import time
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from backend.api.deps import (
    AppRuntime,
    ChatRequest,
    ChatResponse,
    paired_telemetry_context,
)

logger = logging.getLogger("monika.server")


def chat_router(deps: AppRuntime) -> APIRouter:
    router = APIRouter()

    @router.get("/")
    async def root():
        llm = deps.llm_client
        return {
            "name": "Monika AI Agent Backend",
            "version": "0.2.0",
            "status": "online",
            "provider": llm.default_provider,
            "primary_model": llm.active_model(),
        }

    @router.get("/health")
    async def health_check():
        """Проверка здоровья сервиса и компонентов."""
        try:
            llm_status = await deps.llm_client.check_health()
            core = await deps.memory_store.get_core_memory()
            return {
                "status": "healthy",
                "uptime_seconds": round(time.time() - deps.start_time, 2),
                "llm": llm_status,
                "memory": {
                    "player_name": core.player_name,
                    "affection": core.affection_level,
                    "status": core.affection_status,
                    "db_path": str(deps.config.memory.get_resolved_db_path()),
                },
            }
        except Exception:
            logger.exception("Health check failed")
            return JSONResponse(
                status_code=503,
                content={"status": "degraded", "error": "Internal component failure"},
            )

    @router.get("/api/agent/status")
    async def agent_live_status():
        """Текущий краткий статус активности Моники (для плашки ожидания в MAS)."""
        status = getattr(deps.agent_loop, "live_status", None)
        if isinstance(status, dict):
            return {"busy": bool(status.get("busy", False)), "label": str(status.get("label") or "")}
        return {"busy": False, "label": ""}

    @router.get("/api/tools")
    async def list_agent_tools():
        """Список инструментов агента с описанием и профилем разрешений."""
        try:
            registry = deps.agent_loop.tool_registry
            return {
                "count": len(registry.names),
                "tools": registry.describe(),
            }
        except Exception:
            logger.exception("Tools listing failed")
            return JSONResponse(
                status_code=500,
                content={"status": "error", "error": "Tools registry unavailable"},
            )

    @router.post("/api/chat", response_model=ChatResponse)
    async def chat_endpoint(req: ChatRequest, request: Request):
        """
        Главный эндпоинт диалога: принимает реплику из Ren'Py,
        возвращает текст ответа, код спрайта мимики MAS и триггеры.
        """
        try:
            result = await deps.request_deduplicator.run(
                req.request_id,
                lambda: deps.agent_loop.handle_message(
                    message=req.message,
                    player_name=req.player_name,
                    affection=req.affection,
                    location=req.location,
                    context=paired_telemetry_context(req.context, request),
                ),
            )
            return ChatResponse(**result)
        except Exception:
            logger.exception("Agent loop processing error for message: %s", req.message[:50])
            raise HTTPException(
                status_code=500,
                detail="Внутренняя ошибка обработки реплики агентом.",
            )

    @router.get("/api/proactive", response_model=ChatResponse)
    @router.post("/api/proactive", response_model=ChatResponse)
    async def proactive_endpoint(
        request: Request,
        player_name: Optional[str] = None,
        affection: Optional[float] = None,
        location: str = "spaceroom",
    ):
        """
        Эндпоинт генерации проактивной мысли Моники за столом Spaceroom.
        Поддерживает как GET с query-параметрами, так и POST с JSON телом.
        """
        req_context = {}
        if request.method == "POST":
            try:
                body = await request.json()
                if isinstance(body, dict):
                    player_name = body.get("player_name") or player_name
                    if body.get("affection") is not None:
                        try:
                            affection = float(body["affection"])
                        except (ValueError, TypeError):
                            pass
                    location = body.get("location") or location
                    req_context = body.get("context") or {}
            except Exception:
                pass

        try:
            result = await deps.agent_loop.generate_proactive_thought(
                player_name=player_name,
                affection=affection,
                location=location,
                context=paired_telemetry_context(req_context, request),
            )
            return ChatResponse(**result)
        except Exception:
            logger.exception("Error generating proactive thought")
            raise HTTPException(
                status_code=500,
                detail="Внутренняя ошибка генерации проактивной мысли агентом.",
            )

    @router.get("/api/topics/suggest")
    async def suggest_topics_endpoint(limit: int = 5, category: Optional[str] = None):
        """
        Эндпоинт предложения тем для разговора из базы нативных тем MAS и сабмодов.
        """
        topics = await deps.memory_store.get_suggested_topics(limit=limit, category=category)
        return {
            "status": "ok",
            "count": len(topics),
            "topics": [t.model_dump() for t in topics],
        }

    return router
