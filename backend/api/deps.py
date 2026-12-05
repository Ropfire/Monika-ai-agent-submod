"""Shared schemas, authentication helpers, and dynamic runtime state proxy."""
import hmac
import os
from typing import Any, Dict, List, Optional

from fastapi import Request
from pydantic import BaseModel, Field

from backend.perception.transport import telemetry_credentials_valid

DEFAULT_CORS_ORIGINS = [
    "http://127.0.0.1:23333",
    "http://localhost:23333",
    "http://192.168.0.40:23334",
    "https://monika-ai.homeropfire.duckdns.org",
    "https://monika.homeropfire.duckdns.org",
    "https://monika-agent.homeropfire.duckdns.org",
]

PUBLIC_PATHS = {"/", "/health", "/version", "/accessibility"}


def resolve_cors_origins() -> List[str]:
    raw = os.getenv("MONIKA_CORS_ORIGINS", "").strip()
    if raw:
        return [origin.strip() for origin in raw.split(",") if origin.strip()]
    return list(DEFAULT_CORS_ORIGINS)


def api_credentials_valid(
    authorization: Optional[str],
    cookie_token: Optional[str] = None,
    query_token: Optional[str] = None,
) -> bool:
    expected = os.getenv("MONIKA_API_TOKEN", "").strip()
    if not expected:
        return True
    expected_bytes = expected.encode("utf-8")
    if authorization and authorization.startswith("Bearer "):
        if hmac.compare_digest(authorization[7:].strip().encode("utf-8"), expected_bytes):
            return True
    if cookie_token and hmac.compare_digest(cookie_token.strip().encode("utf-8"), expected_bytes):
        return True
    if query_token and hmac.compare_digest(query_token.strip().encode("utf-8"), expected_bytes):
        return True
    return False


def paired_telemetry_context(context: Any, request: Request) -> Dict[str, Any]:
    clean = dict(context) if isinstance(context, dict) else {}
    if not telemetry_credentials_valid(request.headers.get("authorization")):
        clean.pop("client_telemetry", None)
    return clean


class AppRuntime:
    """
    Live attribute proxy pointing at a module or state holder (e.g. `backend.main`).

    Reads attributes dynamically on every access so test suites monkeypatching
    `backend.main.memory_store`, `backend.main.agent_loop`, `backend.main.llm_client`,
    `backend.main.request_deduplicator`, `backend.main.perception_service`, etc.
    transparently affect all registered routers without stale closures.
    """

    def __init__(self, source: Any):
        self._source = source

    def get(self, name: str, default: Any = None) -> Any:
        return getattr(self._source, name, default)

    @property
    def config(self) -> Any:
        return getattr(self._source, "config")

    @property
    def memory_store(self) -> Any:
        return getattr(self._source, "memory_store")

    @property
    def llm_client(self) -> Any:
        return getattr(self._source, "llm_client")

    @property
    def agent_loop(self) -> Any:
        return getattr(self._source, "agent_loop")

    @property
    def request_deduplicator(self) -> Any:
        return getattr(self._source, "request_deduplicator")

    @property
    def perception_service(self) -> Any:
        return getattr(self._source, "perception_service", None)

    @property
    def voice_service(self) -> Any:
        return getattr(self._source, "voice_service", None)

    @property
    def vision_analyzer(self) -> Any:
        return getattr(self._source, "vision_analyzer", None)

    @property
    def session_manager(self) -> Any:
        return getattr(self._source, "session_manager", None)

    @property
    def smarthome_service(self) -> Any:
        return getattr(self._source, "smarthome_service", None)

    @property
    def mood_engine(self) -> Any:
        return getattr(self._source, "mood_engine", None)

    @property
    def reminders_store(self) -> Any:
        return getattr(self._source, "reminders_store", None)

    @property
    def idle_loop(self) -> Any:
        return getattr(self._source, "idle_loop", None)

    @property
    def telegram_bridge(self) -> Any:
        return getattr(self._source, "telegram_bridge", None)

    @property
    def audit_log_path(self) -> Any:
        cfg = self.get("config")
        if cfg is not None and hasattr(cfg, "security"):
            return cfg.security.get_resolved_audit_log()
        return None

    @property
    def action_log_path(self) -> Any:
        cfg = self.get("config")
        if cfg is not None and hasattr(cfg, "security") and hasattr(cfg.security, "get_resolved_action_log"):
            return cfg.security.get_resolved_action_log()
        return None

    @property
    def diary_dir(self) -> Any:
        store = self.get("memory_store")
        if store is not None and getattr(store, "diary_dir", None):
            return store.diary_dir
        cfg = self.get("config")
        if cfg is not None and hasattr(cfg, "memory"):
            return cfg.memory.get_resolved_diary_dir()
        return None

    @property
    def start_time(self) -> float:
        return float(getattr(self._source, "start_time", 0.0))


class ChatRequest(BaseModel):
    message: str = Field(..., description="Реплика игрока")
    player_name: Optional[str] = Field(default=None, description="Имя игрока; при пропуске используется память")
    affection: Optional[float] = Field(default=None, description="Уровень привязанности; при пропуске используется память")
    location: str = Field(default="spaceroom", description="Локация в игре")
    context: Optional[Dict[str, Any]] = Field(default_factory=dict, description="Дополнительный игровой контекст")
    request_id: Optional[str] = Field(default=None, description="Идентификатор хода для безопасных повторов")


class ChatResponse(BaseModel):
    response: str
    expression: str
    emotion: str
    triggers: List[Dict[str, str]]
    message_id: str
    await_input: bool = Field(default=False, description="Ожидает ли Моника ответа от игрока")
    segments: List[Dict[str, Any]] = Field(default_factory=list, description="Сегменты мульти-мимики и озвучки")
    actions: List[str] = Field(default_factory=list, description="Действия kiss, hug и др.")
    tools_used: List[str] = Field(default_factory=list, description="Инструменты, использованные при ответе")
    raw_response: Optional[str] = None


class SynthesizeVoiceRequest(BaseModel):
    text: str
    reference_id: Optional[str] = None
    emotion: Optional[str] = "smile"


class ImportMasRequest(BaseModel):
    data: Optional[Dict[str, Any]] = None


class UserQuizSubmitRequest(BaseModel):
    answers: Dict[str, int] = Field(
        default_factory=dict,
        description="Словарь ответов пользователя: {question_id: selected_index}",
    )
