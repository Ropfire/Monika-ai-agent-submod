"""Unified structured JSONL action logger for every backend and client event.

Provides:
- Thread-safe, size-rotating JSONL log (`backend/data/actions.log` by default)
- Request correlation via `contextvars.ContextVar` (`request_id`)
- Recursive secret redaction & value truncation (never logs raw tokens/keys/base64 blobs)
- Fail-safe writes (disk errors never break runtime requests)
- FastAPI router (`GET /api/actions`, `GET /api/actions/stats`, `POST /api/actions/client`)
"""
from __future__ import annotations

import contextvars
import json
import logging
import os
import threading
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

logger = logging.getLogger("monika.actions")

_request_id_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "monika_action_request_id", default=None
)

SECRET_KEY_MARKERS = (
    "key",
    "token",
    "password",
    "secret",
    "authorization",
    "cookie",
    "bearer",
    "audio_base64",
    "image_base64",
    "screenshot",
)
MAX_STRING_LEN = 240
MAX_LIST_ITEMS = 25
MAX_DICT_ITEMS = 40
MAX_TAIL_BYTES = 2 * 1024 * 1024


def get_request_id() -> Optional[str]:
    return _request_id_var.get()


def set_request_id(request_id: Optional[str]) -> contextvars.Token:
    return _request_id_var.set(request_id)


def reset_request_id(token: contextvars.Token) -> None:
    _request_id_var.reset(token)


def new_request_id() -> str:
    return uuid.uuid4().hex[:12]


def sanitize_details(value: Any, _depth: int = 0) -> Any:
    """Recursively mask sensitive fields and bound sizes for safe logging."""
    if _depth > 4:
        return "<depth-limit>"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, bytes):
        return f"<bytes:{len(value)}>"
    if isinstance(value, str):
        if len(value) > MAX_STRING_LEN:
            return value[:MAX_STRING_LEN] + "…"
        return value
    if isinstance(value, dict):
        cleaned: Dict[str, Any] = {}
        for idx, (k, v) in enumerate(value.items()):
            if idx >= MAX_DICT_ITEMS:
                cleaned["_truncated_keys"] = len(value) - MAX_DICT_ITEMS
                break
            key_str = str(k)
            lower_key = key_str.lower()
            if any(marker in lower_key for marker in SECRET_KEY_MARKERS):
                cleaned[key_str] = "***"
            else:
                cleaned[key_str] = sanitize_details(v, _depth + 1)
        return cleaned
    if isinstance(value, (list, tuple, set)):
        seq = list(value)
        items = [sanitize_details(item, _depth + 1) for item in seq[:MAX_LIST_ITEMS]]
        if len(seq) > MAX_LIST_ITEMS:
            items.append(f"<+{len(seq) - MAX_LIST_ITEMS} more>")
        return items
    text = str(value)
    return text[:MAX_STRING_LEN] + "…" if len(text) > MAX_STRING_LEN else text


class ActionLogger:
    """Append-only structured JSONL logger with size rotation and query helpers."""

    def __init__(
        self,
        log_path: Path,
        max_bytes: int = 10 * 1024 * 1024,
        backup_count: int = 3,
    ):
        self.log_path = Path(log_path)
        self.max_bytes = max(64 * 1024, int(max_bytes))
        self.backup_count = max(1, int(backup_count))
        self._lock = threading.Lock()

    def _rotate_if_needed(self) -> None:
        if not self.log_path.exists():
            return
        try:
            if self.log_path.stat().st_size < self.max_bytes:
                return
        except OSError:
            return

        for idx in range(self.backup_count, 0, -1):
            src = self.log_path if idx == 1 else Path(f"{self.log_path}.{idx - 1}")
            dst = Path(f"{self.log_path}.{idx}")
            if src.exists():
                try:
                    if dst.exists():
                        dst.unlink()
                    src.replace(dst)
                except OSError:
                    pass

    def log(
        self,
        category: str,
        action: str,
        *,
        status: str = "ok",
        actor: str = "system",
        details: Optional[Dict[str, Any]] = None,
        duration_ms: Optional[float] = None,
        request_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        record: Dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "category": str(category or "system")[:48],
            "action": str(action or "event")[:96],
            "status": str(status or "ok")[:24],
            "actor": str(actor or "system")[:32],
            "request_id": request_id or get_request_id(),
            "details": sanitize_details(details or {}),
        }
        if duration_ms is not None:
            record["duration_ms"] = round(float(duration_ms), 2)

        line = json.dumps(record, ensure_ascii=False, separators=(",", ":"))

        with self._lock:
            try:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                self._rotate_if_needed()
                with open(self.log_path, "a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
            except Exception:
                logger.debug("Failed to write action log entry to %s", self.log_path, exc_info=True)

        if status == "error":
            logger.warning("[ACTION] %s.%s status=%s actor=%s", record["category"], record["action"], status, record["actor"])
        else:
            logger.debug("[ACTION] %s.%s status=%s actor=%s", record["category"], record["action"], status, record["actor"])

        return record

    def read_recent(
        self,
        *,
        limit: int = 100,
        category: Optional[str] = None,
        action: Optional[str] = None,
        status: Optional[str] = None,
        actor: Optional[str] = None,
        query: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        if not self.log_path.is_file():
            return []

        try:
            file_size = self.log_path.stat().st_size
            with open(self.log_path, "rb") as handle:
                if file_size > MAX_TAIL_BYTES:
                    handle.seek(file_size - MAX_TAIL_BYTES)
                    handle.readline()  # discard partial line
                raw = handle.read().decode("utf-8", "replace")
        except OSError:
            return []

        cat_f = (category or "").strip().lower()
        act_f = (action or "").strip().lower()
        st_f = (status or "").strip().lower()
        actor_f = (actor or "").strip().lower()
        q_f = (query or "").strip().lower()

        entries: List[Dict[str, Any]] = []
        for line in reversed(raw.splitlines()):
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if not isinstance(item, dict):
                continue
            if cat_f and str(item.get("category", "")).lower() != cat_f:
                continue
            if act_f and act_f not in str(item.get("action", "")).lower():
                continue
            if st_f and str(item.get("status", "")).lower() != st_f:
                continue
            if actor_f and str(item.get("actor", "")).lower() != actor_f:
                continue
            if q_f and q_f not in line.lower():
                continue
            entries.append(item)
            if len(entries) >= limit:
                break

        return entries

    def stats(self, sample_limit: int = 500) -> Dict[str, Any]:
        recent = self.read_recent(limit=sample_limit)
        by_category = Counter(str(item.get("category", "unknown")) for item in recent)
        by_status = Counter(str(item.get("status", "unknown")) for item in recent)
        by_actor = Counter(str(item.get("actor", "unknown")) for item in recent)
        size_bytes = 0
        try:
            if self.log_path.is_file():
                size_bytes = self.log_path.stat().st_size
        except OSError:
            pass
        return {
            "log_path": str(self.log_path),
            "size_bytes": size_bytes,
            "sampled_count": len(recent),
            "by_category": dict(by_category),
            "by_status": dict(by_status),
            "by_actor": dict(by_actor),
            "latest_ts": recent[0].get("ts") if recent else None,
        }


_singleton_lock = threading.Lock()
_singleton_logger: Optional[ActionLogger] = None
_singleton_path: Optional[str] = None


def _resolve_default_path() -> Path:
    env_path = os.getenv("MONIKA_ACTION_LOG_PATH", "").strip()
    if env_path:
        return Path(env_path)
    try:
        from backend.config import config

        if hasattr(config, "security") and hasattr(config.security, "get_resolved_action_log"):
            return config.security.get_resolved_action_log()
    except Exception:
        pass
    return Path(__file__).resolve().parents[2] / "backend" / "data" / "actions.log"


def get_action_logger() -> ActionLogger:
    """Return process-wide ActionLogger, refreshing if MONIKA_ACTION_LOG_PATH changes."""
    global _singleton_logger, _singleton_path
    resolved = str(_resolve_default_path())
    with _singleton_lock:
        if _singleton_logger is None or _singleton_path != resolved:
            _singleton_logger = ActionLogger(Path(resolved))
            _singleton_path = resolved
        return _singleton_logger


def reset_action_logger(log_path: Optional[Path] = None) -> ActionLogger:
    """Rebind the global ActionLogger (primarily for isolated tests)."""
    global _singleton_logger, _singleton_path
    target = Path(log_path) if log_path is not None else _resolve_default_path()
    with _singleton_lock:
        _singleton_logger = ActionLogger(target)
        _singleton_path = str(target)
        return _singleton_logger


def log_action(
    category: str,
    action: str,
    *,
    status: str = "ok",
    actor: str = "system",
    details: Optional[Dict[str, Any]] = None,
    duration_ms: Optional[float] = None,
    request_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Convenience function to log any action anywhere in the backend."""
    return get_action_logger().log(
        category,
        action,
        status=status,
        actor=actor,
        details=details,
        duration_ms=duration_ms,
        request_id=request_id,
    )


class ClientActionEvent(BaseModel):
    action: str = Field(..., min_length=1, max_length=96)
    status: str = Field(default="ok", max_length=24)
    details: Dict[str, Any] = Field(default_factory=dict)


def action_log_router(logger_provider=None) -> APIRouter:
    """Expose `/api/actions`, `/api/actions/stats`, and `/api/actions/client`."""
    router = APIRouter()

    def _get() -> ActionLogger:
        if callable(logger_provider):
            inst = logger_provider()
            if inst is not None:
                return inst
        return get_action_logger()

    @router.get("/api/actions")
    async def list_actions(
        limit: int = Query(default=100, ge=1, le=500),
        category: Optional[str] = Query(default=None),
        action: Optional[str] = Query(default=None),
        status: Optional[str] = Query(default=None),
        actor: Optional[str] = Query(default=None),
        q: Optional[str] = Query(default=None),
    ):
        inst = _get()
        entries = inst.read_recent(
            limit=limit,
            category=category,
            action=action,
            status=status,
            actor=actor,
            query=q,
        )
        return {
            "count": len(entries),
            "entries": entries,
        }

    @router.get("/api/actions/stats")
    async def actions_stats():
        return _get().stats()

    @router.post("/api/actions/client")
    async def ingest_client_action(event: ClientActionEvent):
        if len(json.dumps(event.details, ensure_ascii=False)) > 4096:
            raise HTTPException(status_code=413, detail="Client action payload too large")
        record = _get().log(
            "client",
            event.action,
            status=event.status,
            actor="client",
            details=event.details,
        )
        return {"accepted": True, "ts": record["ts"], "action": record["action"]}

    return router


async def run_api_token_and_action_middleware(
    request: Request,
    call_next,
    *,
    public_paths,
    credentials_validator,
):
    """Unified HTTP middleware: X-Request-ID correlation, MONIKA_API_TOKEN guard, and action logging."""
    import hmac as _hmac

    req_id = (request.headers.get("x-request-id") or "").strip()[:32] or new_request_id()
    token_ctx = set_request_id(req_id)
    started = time.perf_counter()
    path = request.url.path
    method = request.method
    client_host = request.client.host if request.client else "unknown"

    try:
        expected = os.getenv("MONIKA_API_TOKEN", "").strip()
        if expected and method != "OPTIONS" and path not in public_paths and not path.startswith("/api/perception/"):
            auth = request.headers.get("authorization")
            cookie_tok = request.cookies.get("monika_api_token")
            query_tok = request.query_params.get("token") if path == "/dashboard" else None
            if not credentials_validator(auth, cookie_tok, query_tok):
                dur_ms = (time.perf_counter() - started) * 1000.0
                log_action(
                    "auth",
                    "auth.denied",
                    status="denied",
                    actor="unknown",
                    duration_ms=dur_ms,
                    details={"method": method, "path": path, "client": client_host},
                )
                resp = JSONResponse(status_code=401, content={"detail": "Unauthorized"})
                resp.headers["X-Request-ID"] = req_id
                return resp

            response = await call_next(request)
            if path == "/dashboard" and query_tok and _hmac.compare_digest(
                query_tok.strip().encode("utf-8"), expected.encode("utf-8")
            ):
                response.set_cookie(
                    key="monika_api_token",
                    value=expected,
                    httponly=True,
                    samesite="lax",
                    secure=(request.url.scheme == "https"),
                )
        else:
            response = await call_next(request)

        dur_ms = (time.perf_counter() - started) * 1000.0
        response.headers["X-Request-ID"] = req_id
        if path != "/health":
            log_action(
                "http",
                f"http.{method.lower()}",
                status="ok" if response.status_code < 400 else ("denied" if response.status_code in (401, 403) else "error"),
                actor="client",
                duration_ms=dur_ms,
                details={
                    "method": method,
                    "path": path,
                    "status_code": response.status_code,
                    "client": client_host,
                },
            )
        return response
    except Exception as exc:
        dur_ms = (time.perf_counter() - started) * 1000.0
        log_action(
            "http",
            f"http.{method.lower()}",
            status="error",
            actor="client",
            duration_ms=dur_ms,
            details={"method": method, "path": path, "error": type(exc).__name__},
        )
        raise
    finally:
        reset_request_id(token_ctx)
