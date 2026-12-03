"""Modular FastAPI routers and shared runtime dependency proxy for Monika backend."""
from backend.api.deps import (
    AppRuntime,
    ChatRequest,
    ChatResponse,
    ImportMasRequest,
    PUBLIC_PATHS,
    SynthesizeVoiceRequest,
    UserQuizSubmitRequest,
    api_credentials_valid,
    paired_telemetry_context,
    resolve_cors_origins,
)
from backend.api.chat import chat_router
from backend.api.maica import maica_router, OFFLINE_CITIES_COORDINATES, geocode_location
from backend.api.memory_routes import memory_router

__all__ = [
    "AppRuntime",
    "ChatRequest",
    "ChatResponse",
    "ImportMasRequest",
    "OFFLINE_CITIES_COORDINATES",
    "PUBLIC_PATHS",
    "SynthesizeVoiceRequest",
    "UserQuizSubmitRequest",
    "api_credentials_valid",
    "chat_router",
    "geocode_location",
    "maica_router",
    "memory_router",
    "paired_telemetry_context",
    "resolve_cors_origins",
]
