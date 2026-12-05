"""FastAPI router and data helpers for Monika AI Agent Web Dashboard v2."""
from collections.abc import Mapping
from datetime import datetime, timezone
import inspect
import json
import logging
from pathlib import Path
from typing import Any, Callable, Dict, List, Literal, Optional, Tuple

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from backend.dashboard.templates import render_dashboard_page
from backend.memory.models import CoreMemoryBlock, Fact

logger = logging.getLogger("monika.dashboard")

VALID_FACT_KINDS = ("rule", "preference", "fact", "milestone", "todo", "topic_ref", "intent", "procedural")
VALID_FACT_SCOPES = ("user", "agent", "session")
MAX_DIARY_READ_BYTES = 512 * 1024
MAX_AUDIT_READ_BYTES = 1024 * 1024


class CreateFactRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=2000)
    kind: Literal["rule", "preference", "fact", "milestone", "todo", "topic_ref", "intent", "procedural"] = "fact"
    scope: Literal["user", "agent", "session"] = "user"
    category: str = Field(default="general", min_length=1, max_length=64)
    importance: float = Field(default=0.7, ge=0.0, le=1.0)
    cue: Optional[str] = Field(default=None, max_length=200)
    tags: List[str] = Field(default_factory=list)


class RetractFactRequest(BaseModel):
    reason: str = Field(default="Отозвано через Dashboard", max_length=500)


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


def _dep(deps: Any, name: str, default: Any = None) -> Any:
    if deps is None:
        return default
    if isinstance(deps, Mapping):
        return deps.get(name, default)
    return getattr(deps, name, default)


def _resolve_deps(deps_provider: Any) -> Any:
    if callable(deps_provider):
        return deps_provider()
    return deps_provider


def _resolve_diary_dir(deps: Any) -> Optional[Path]:
    explicit = _dep(deps, "diary_dir")
    if explicit:
        return Path(explicit)
    store = _dep(deps, "memory_store")
    if store is not None and getattr(store, "diary_dir", None):
        return Path(store.diary_dir)
    cfg = _dep(deps, "config")
    mem_cfg = getattr(cfg, "memory", None)
    if mem_cfg is not None and hasattr(mem_cfg, "get_resolved_diary_dir"):
        return Path(mem_cfg.get_resolved_diary_dir())
    return None


def _resolve_audit_log_path(deps: Any) -> Optional[Path]:
    explicit = _dep(deps, "audit_log_path")
    if explicit:
        return Path(explicit)
    cfg = _dep(deps, "config")
    sec_cfg = getattr(cfg, "security", None)
    if sec_cfg is not None and hasattr(sec_cfg, "get_resolved_audit_log"):
        return Path(sec_cfg.get_resolved_audit_log())
    return None


def resolve_safe_diary_path(diary_root: Path, filename: str) -> Tuple[Path, str, str]:
    """Validate and resolve a diary/note Markdown file path without path traversal.

    Only permits:
      - `<diary_root>/<name>.md`
      - `<diary_root>/notes/<name>.md`

    Blocks `..`, backslashes, absolute paths, drive letters, null/control bytes,
    hidden dotfiles, non-.md extensions, deeper nesting, and symlinks.
    """
    if not isinstance(filename, str) or not filename.strip():
        raise HTTPException(status_code=400, detail="Некорректное имя файла")

    if (
        "\\" in filename
        or "\x00" in filename
        or ":" in filename
        or ".." in filename
        or filename.startswith("/")
        or filename.endswith("/")
        or any(ord(ch) < 32 for ch in filename)
    ):
        raise HTTPException(status_code=400, detail="Недопустимый путь к файлу")

    parts = filename.split("/")
    if len(parts) == 1:
        kind = "diary"
        leaf = parts[0]
        allowed_parent_rel = Path(".")
    elif len(parts) == 2 and parts[0] == "notes":
        kind = "note"
        leaf = parts[1]
        allowed_parent_rel = Path("notes")
    else:
        raise HTTPException(
            status_code=400,
            detail="Разрешены только файлы memory_diary/*.md и memory_diary/notes/*.md",
        )

    if not leaf or leaf in (".", "..") or leaf.startswith("."):
        raise HTTPException(status_code=400, detail="Недопустимое имя файла")

    if not leaf.lower().endswith(".md"):
        raise HTTPException(status_code=400, detail="Разрешены только Markdown-файлы (.md)")

    base_resolved = diary_root.resolve(strict=False)

    if kind == "note":
        notes_dir = diary_root / "notes"
        if notes_dir.is_symlink():
            raise HTTPException(status_code=403, detail="Доступ к символической ссылке запрещён")

    candidate = diary_root / allowed_parent_rel / leaf
    if candidate.is_symlink():
        raise HTTPException(status_code=403, detail="Доступ к символической ссылке запрещён")

    resolved = candidate.resolve(strict=False)
    expected_parent = (base_resolved / allowed_parent_rel).resolve(strict=False)

    if not resolved.is_relative_to(base_resolved) or resolved.parent != expected_parent:
        raise HTTPException(status_code=403, detail="Выход за пределы каталога дневника запрещён")

    if not resolved.is_file():
        raise HTTPException(status_code=404, detail="Файл дневника не найден")

    rel_norm = f"notes/{leaf}" if kind == "note" else leaf
    return resolved, rel_norm, kind


def list_diary_files(diary_root: Optional[Path]) -> List[Dict[str, Any]]:
    """Safely enumerate `*.md` files under `diary_root` and `diary_root/notes`."""
    if diary_root is None or not diary_root.is_dir() or diary_root.is_symlink():
        return []

    base_resolved = diary_root.resolve(strict=False)
    entries: List[Dict[str, Any]] = []

    def _collect(directory: Path, kind: str, prefix: str) -> None:
        if not directory.is_dir() or directory.is_symlink():
            return
        expected_parent = directory.resolve(strict=False)
        if not expected_parent.is_relative_to(base_resolved):
            return
        for item in directory.iterdir():
            if item.is_symlink() or item.name.startswith(".") or not item.name.lower().endswith(".md"):
                continue
            resolved = item.resolve(strict=False)
            if not resolved.is_file() or resolved.parent != expected_parent:
                continue
            try:
                stat = resolved.stat()
            except OSError:
                continue
            entries.append({
                "filename": f"{prefix}{item.name}",
                "title": item.stem,
                "kind": kind,
                "size": stat.st_size,
                "modified": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
            })

    _collect(diary_root, "diary", "")
    _collect(diary_root / "notes", "note", "notes/")
    entries.sort(key=lambda e: (e["modified"], e["filename"]), reverse=True)
    return entries


def tail_audit_log(
    audit_path: Optional[Path],
    *,
    limit: int = 100,
    action: Optional[str] = None,
    allowed: Optional[bool] = None,
) -> Dict[str, Any]:
    """Safely tail the last N JSONL entries from `audit.log` (newest first)."""
    safe_limit = max(1, min(500, int(limit)))
    if audit_path is None or not audit_path.is_file():
        return {
            "status": "ok",
            "path_exists": False,
            "count": 0,
            "entries": [],
        }

    file_size = audit_path.stat().st_size
    read_offset = max(0, file_size - MAX_AUDIT_READ_BYTES)
    with open(audit_path, "rb") as handle:
        if read_offset > 0:
            handle.seek(read_offset)
        raw_bytes = handle.read(MAX_AUDIT_READ_BYTES)

    text = raw_bytes.decode("utf-8", errors="replace")
    lines = text.splitlines()
    if read_offset > 0 and lines:
        # Discard potentially truncated first line after seeking into the middle of a file.
        lines = lines[1:]

    action_filter = action.strip().lower() if action else ""
    parsed: List[Dict[str, Any]] = []
    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if not isinstance(obj, dict):
                obj = {"raw": line[:500], "parse_error": True}
        except json.JSONDecodeError:
            obj = {"raw": line[:500], "parse_error": True}

        if action_filter and action_filter not in str(obj.get("action", "")).lower():
            continue
        if allowed is not None and obj.get("allowed") is not allowed:
            continue
        parsed.append(obj)

    tailed = list(reversed(parsed[-safe_limit:]))
    return {
        "status": "ok",
        "path_exists": True,
        "count": len(tailed),
        "entries": tailed,
    }


async def _safe_mood_snapshot(mood_engine: Any, fallback_label: str) -> Dict[str, Any]:
    if mood_engine is not None and hasattr(mood_engine, "snapshot"):
        try:
            snap = await _maybe_await(mood_engine.snapshot())
            if isinstance(snap, dict):
                return {"available": True, **snap}
        except Exception:
            logger.warning("Failed to read mood_engine.snapshot()", exc_info=True)
    return {
        "available": False,
        "label": fallback_label,
        "valence": None,
        "energy": None,
        "affection_warmth": None,
    }


async def _safe_voice_status(voice_service: Any) -> Dict[str, Any]:
    if voice_service is None:
        return {
            "available": False,
            "silent_mode": True,
            "tts_url": None,
            "stt_backend": None,
            "cache_entries": 0,
        }
    try:
        if hasattr(voice_service, "status"):
            st = await _maybe_await(voice_service.status())
            if isinstance(st, dict):
                return {"available": True, **st}
        cache_entries = getattr(voice_service, "cache_entries", None)
        if cache_entries is None:
            cache_obj = getattr(voice_service, "_cache", None)
            cache_entries = len(cache_obj) if cache_obj is not None else 0
        stt_backend = getattr(voice_service, "stt_backend", None)
        if stt_backend is None and hasattr(voice_service, "detect_stt_backend"):
            stt_backend = voice_service.detect_stt_backend()
        return {
            "available": True,
            "silent_mode": bool(getattr(voice_service, "silent_mode", True)),
            "tts_url": getattr(voice_service, "fish_audio_url", None),
            "stt_backend": stt_backend,
            "cache_entries": int(cache_entries),
        }
    except Exception:
        logger.warning("Failed to inspect voice_service", exc_info=True)
        return {"available": False, "silent_mode": True, "tts_url": None, "stt_backend": None, "cache_entries": 0}


async def _safe_idle_status(idle_loop: Any) -> Dict[str, Any]:
    if idle_loop is not None and hasattr(idle_loop, "status"):
        try:
            st = await _maybe_await(idle_loop.status())
            if isinstance(st, dict):
                return {"available": True, **st}
        except Exception:
            logger.warning("Failed to inspect idle_loop.status()", exc_info=True)
    return {
        "available": False,
        "enabled": False,
        "cycles_completed": 0,
        "last_reflection": None,
        "welcome_back_note": None,
    }


async def _safe_telegram_status(telegram_bridge: Any) -> Dict[str, Any]:
    if telegram_bridge is not None and hasattr(telegram_bridge, "status"):
        try:
            st = await _maybe_await(telegram_bridge.status())
            if isinstance(st, dict):
                return {"available": True, **st}
        except Exception:
            logger.warning("Failed to inspect telegram_bridge.status()", exc_info=True)
    return {"available": False, "running": False, "allowed_users_count": 0}


def _safe_perception_status(perception_service: Any, cfg: Any = None) -> Dict[str, Any]:
    p_cfg = getattr(cfg, "perception", None)
    enabled = bool(getattr(p_cfg, "enabled", perception_service is not None))
    if perception_service is None:
        return {
            "available": False,
            "enabled": enabled,
            "source_mode": getattr(p_cfg, "source_mode", None),
            "latest": {},
            "latest_text": "",
            "dwell": {},
        }
    try:
        latest = perception_service.latest() if hasattr(perception_service, "latest") else {}
        latest_text = perception_service.latest_text() if hasattr(perception_service, "latest_text") else ""
        dwell = (
            perception_service.dwell_tracker.snapshot()
            if hasattr(perception_service, "dwell_tracker") and perception_service.dwell_tracker is not None
            else {}
        )
        return {
            "available": True,
            "enabled": True,
            "source_mode": getattr(perception_service, "source_mode", getattr(p_cfg, "source_mode", None)),
            "latest": dict(latest) if isinstance(latest, dict) else {},
            "latest_text": str(latest_text or ""),
            "dwell": dwell,
        }
    except Exception:
        logger.warning("Failed to inspect perception_service", exc_info=True)
        return {"available": False, "enabled": enabled, "source_mode": None, "latest": {}, "latest_text": "", "dwell": {}}


async def _safe_vision_status(vision_analyzer: Any) -> Dict[str, Any]:
    if vision_analyzer is None:
        return {
            "available": False,
            "enabled": False,
            "active": False,
            "privacy_mode": False,
            "proactive_cooldown_seconds": 900,
        }
    try:
        st = await _maybe_await(vision_analyzer.status())
        if isinstance(st, dict):
            return {"available": True, **st}
    except Exception:
        logger.warning("Failed to inspect vision_analyzer.status()", exc_info=True)
    return {"available": False, "enabled": False, "active": False, "privacy_mode": False}


async def _safe_sessions_status(session_manager: Any, memory_store: Any) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "available": session_manager is not None,
        "active_session": None,
        "recent_completed": [],
        "persisted_sessions": [],
        "proactive_cooldown_seconds": 900,
    }
    if session_manager is not None and hasattr(session_manager, "snapshot_status"):
        try:
            snap = session_manager.snapshot_status()
            if isinstance(snap, dict):
                data.update(snap)
        except Exception:
            logger.warning("Failed to inspect session_manager.snapshot_status()", exc_info=True)
    if memory_store is not None and hasattr(memory_store, "get_recent_activity_sessions"):
        try:
            persisted = await memory_store.get_recent_activity_sessions(limit=8)
            data["persisted_sessions"] = persisted or []
        except Exception:
            logger.debug("Failed to read persisted activity_sessions", exc_info=True)
    return data


async def _safe_smarthome_status(smarthome_service: Any) -> Dict[str, Any]:
    if smarthome_service is None:
        return {
            "available": False,
            "enabled": False,
            "configured": False,
            "rest_connected": False,
            "ws_connected": False,
            "policy_mode": "allow_all",
            "recent_events": [],
        }
    try:
        st = await _maybe_await(smarthome_service.status())
        if isinstance(st, dict):
            return {"available": True, **st}
    except Exception:
        logger.warning("Failed to inspect smarthome_service.status()", exc_info=True)
    return {"available": False, "enabled": False, "configured": False}


async def _count_store_items(memory_store: Any) -> Tuple[int, int]:
    """Return `(active_facts_count, episodes_count)` cleanly for SQLite or fake stores."""
    facts_count = 0
    episodes_count = 0
    if memory_store is None:
        return 0, 0

    db = getattr(memory_store, "_db", None)
    if db is not None:
        try:
            cur = await db.execute("SELECT COUNT(*) FROM facts WHERE status = 'active'")
            row = await cur.fetchone()
            facts_count = int(row[0]) if row else 0

            cur_ep = await db.execute("SELECT COUNT(*) FROM episodes")
            row_ep = await cur_ep.fetchone()
            episodes_count = int(row_ep[0]) if row_ep else 0
            return facts_count, episodes_count
        except Exception:
            logger.debug("Direct SQL count failed, falling back to MemoryStore methods")

    if hasattr(memory_store, "list_active_facts"):
        try:
            facts = await memory_store.list_active_facts(limit=1000)
            facts_count = len(facts)
        except Exception:
            pass

    if hasattr(memory_store, "get_recent_episodes"):
        try:
            episodes = await memory_store.get_recent_episodes(limit=1000)
            episodes_count = len(episodes)
        except Exception:
            pass

    return facts_count, episodes_count


async def _count_pending_reminders(reminders_store: Any) -> int:
    if reminders_store is None:
        return 0
    try:
        if hasattr(reminders_store, "count_pending"):
            return int(await _maybe_await(reminders_store.count_pending()))
        if hasattr(reminders_store, "list_reminders"):
            items = await _maybe_await(reminders_store.list_reminders(status="pending", limit=500))
            return len(items) if items is not None else 0
        return 0
    except Exception:
        logger.warning("Failed to count reminders", exc_info=True)
        return 0


async def render_dashboard_html(
    memory_store: Any,
    llm_client: Any = None,
    *,
    config: Any = None,
    perception_service: Any = None,
    voice_service: Any = None,
    idle_loop: Any = None,
    mood_engine: Any = None,
    reminders_store: Any = None,
    telegram_bridge: Any = None,
    audit_log_path: Any = None,
) -> str:
    """Render Web Dashboard v2 HTML string; safe for `main.dashboard()` delegation."""
    del perception_service, idle_loop, reminders_store, telegram_bridge, audit_log_path

    core = await memory_store.get_core_memory() if memory_store is not None else CoreMemoryBlock()
    recent: List[Any] = []
    if memory_store is not None and hasattr(memory_store, "get_recent_episodes"):
        recent = await memory_store.get_recent_episodes(limit=10)

    active_model = "unknown"
    provider = "unknown"
    if llm_client is not None:
        if hasattr(llm_client, "active_model"):
            try:
                active_model = str(llm_client.active_model() or "не задана")
            except Exception:
                active_model = "unknown"
        provider = str(getattr(llm_client, "default_provider", None) or "unknown")
    elif config is not None:
        provider = str(getattr(getattr(config, "llm", None), "default_provider", "unknown"))

    mood_snap = await _safe_mood_snapshot(mood_engine, core.monika_mood)
    voice_st = await _safe_voice_status(voice_service)

    return render_dashboard_page(
        core=core,
        recent_episodes=recent,
        active_model=active_model,
        provider=provider,
        mood_snapshot=mood_snap,
        silent_mode=bool(voice_st.get("silent_mode", True)),
    )


def dashboard_router(deps_provider: Callable[[], Any]) -> APIRouter:
    """Create the FastAPI router for Web Dashboard v2 and its API endpoints.

    `deps_provider()` should return a dict or object containing:
      - `memory_store` (required)
      - `llm_client` (optional)
      - `config` (optional)
      - `perception_service` (optional)
      - `voice_service` (optional)
      - `idle_loop` (optional)
      - `mood_engine` (optional)
      - `reminders_store` (optional)
      - `telegram_bridge` (optional)
      - `audit_log_path` (optional)
      - `diary_dir` (optional)
    """
    router = APIRouter(tags=["dashboard"])

    @router.get("/dashboard", response_class=HTMLResponse)
    async def get_dashboard():
        try:
            deps = _resolve_deps(deps_provider)
            html_content = await render_dashboard_html(
                memory_store=_dep(deps, "memory_store"),
                llm_client=_dep(deps, "llm_client"),
                config=_dep(deps, "config"),
                perception_service=_dep(deps, "perception_service"),
                voice_service=_dep(deps, "voice_service"),
                idle_loop=_dep(deps, "idle_loop"),
                mood_engine=_dep(deps, "mood_engine"),
                reminders_store=_dep(deps, "reminders_store"),
                telegram_bridge=_dep(deps, "telegram_bridge"),
                audit_log_path=_dep(deps, "audit_log_path"),
            )
            return HTMLResponse(content=html_content)
        except Exception:
            logger.exception("Dashboard v2 rendering error")
            return HTMLResponse(
                content="<h1>Ошибка загрузки панели управления</h1>",
                status_code=500,
            )

    @router.get("/api/dashboard/overview")
    async def get_dashboard_overview():
        deps = _resolve_deps(deps_provider)
        store = _dep(deps, "memory_store")
        llm = _dep(deps, "llm_client")
        cfg = _dep(deps, "config")

        core = await store.get_core_memory() if store is not None else CoreMemoryBlock()
        facts_count, episodes_count = await _count_store_items(store)
        reminders_count = await _count_pending_reminders(_dep(deps, "reminders_store"))
        diary_files = list_diary_files(_resolve_diary_dir(deps))

        active_model = None
        provider = None
        if llm is not None:
            provider = getattr(llm, "default_provider", None)
            if hasattr(llm, "active_model"):
                try:
                    active_model = llm.active_model()
                except Exception:
                    active_model = None
        if provider is None and cfg is not None:
            provider = getattr(getattr(cfg, "llm", None), "default_provider", None)

        return {
            "status": "ok",
            "core_memory": core.model_dump(mode="json"),
            "llm": {
                "provider": provider or "unknown",
                "active_model": active_model or "unknown",
            },
            "mood": await _safe_mood_snapshot(_dep(deps, "mood_engine"), core.monika_mood),
            "voice": await _safe_voice_status(_dep(deps, "voice_service")),
            "idle": await _safe_idle_status(_dep(deps, "idle_loop")),
            "telegram": await _safe_telegram_status(_dep(deps, "telegram_bridge")),
            "perception": _safe_perception_status(_dep(deps, "perception_service"), cfg),
            "vision": await _safe_vision_status(_dep(deps, "vision_analyzer")),
            "activity_sessions": await _safe_sessions_status(_dep(deps, "session_manager"), store),
            "smarthome": await _safe_smarthome_status(_dep(deps, "smarthome_service")),
            "counts": {
                "facts": facts_count,
                "episodes": episodes_count,
                "reminders": reminders_count,
                "diary_files": len(diary_files),
            },
        }

    @router.get("/api/memory/facts")
    async def list_or_search_facts(
        q: str = "",
        kind: Optional[str] = None,
        scope: Optional[str] = None,
        category: Optional[str] = None,
        include_history: bool = False,
        limit: int = Query(default=50, ge=1, le=200),
    ):
        deps = _resolve_deps(deps_provider)
        store = _dep(deps, "memory_store")
        if store is None:
            raise HTTPException(status_code=503, detail="Хранилище памяти недоступно")

        clean_kind = (kind or "").strip() or None
        if clean_kind is not None and clean_kind not in VALID_FACT_KINDS:
            raise HTTPException(status_code=400, detail="Неизвестный тип факта")

        clean_scope = (scope or "").strip().lower() or None
        if clean_scope is not None and clean_scope != "all" and clean_scope not in VALID_FACT_SCOPES:
            raise HTTPException(status_code=400, detail="Неизвестный скоуп факта")

        clean_cat = (category or "").strip() or None
        query_text = (q or "").strip()

        results: List[Dict[str, Any]] = []
        if query_text:
            fetch_limit = min(200, limit * 3) if (clean_kind or clean_scope) else limit
            try:
                items = await store.recall_facts(
                    query=query_text,
                    limit=fetch_limit,
                    category=clean_cat,
                    scope=clean_scope,
                    kinds=[clean_kind] if clean_kind else None,
                )
            except TypeError:
                items = await store.recall_facts(query=query_text, limit=fetch_limit, category=clean_cat)
            for item in items:
                if clean_kind and item.fact.kind != clean_kind:
                    continue
                if clean_scope and clean_scope != "all" and getattr(item.fact, "scope", "user") != clean_scope:
                    continue
                payload = item.fact.model_dump(mode="json")
                payload["score"] = item.score
                payload["recency_score"] = item.recency_score
                payload["importance_score"] = item.importance_score
                payload["relevance_score"] = item.relevance_score
                payload["graph_boost"] = getattr(item, "graph_boost", 0.0)
                results.append(payload)
                if len(results) >= limit:
                    break
        else:
            try:
                facts = await store.list_active_facts(
                    kinds=[clean_kind] if clean_kind else None,
                    limit=limit if not clean_cat else min(200, limit * 3),
                    scope=clean_scope,
                    include_history=include_history,
                )
            except TypeError:
                facts = await store.list_active_facts(
                    kinds=[clean_kind] if clean_kind else None,
                    limit=limit if not clean_cat else min(200, limit * 3),
                )
            for fact in facts:
                if clean_cat and fact.category != clean_cat:
                    continue
                results.append(fact.model_dump(mode="json"))
                if len(results) >= limit:
                    break

        return {
            "status": "ok",
            "query": query_text,
            "kind": clean_kind or "",
            "scope": clean_scope or "",
            "include_history": include_history,
            "count": len(results),
            "facts": results,
        }

    @router.post("/api/memory/facts")
    async def create_fact(req: CreateFactRequest):
        deps = _resolve_deps(deps_provider)
        store = _dep(deps, "memory_store")
        if store is None:
            raise HTTPException(status_code=503, detail="Хранилище памяти недоступно")

        clean_content = req.content.strip()
        if not clean_content:
            raise HTTPException(status_code=400, detail="Текст факта не может быть пустым")

        fact = Fact(
            content=clean_content,
            kind=req.kind,
            scope=req.scope,
            category=req.category.strip() or "general",
            importance=req.importance,
            source="user_input",
            cue=req.cue.strip() if req.cue else None,
            tags=[str(t).strip()[:40] for t in req.tags[:20] if str(t).strip()],
        )
        fact_id = await store.remember_fact(fact)
        return {
            "status": "ok",
            "id": fact_id,
            "fact": fact.model_dump(mode="json"),
        }

    @router.get("/api/memory/facts/{fact_id}/history")
    async def get_fact_history_endpoint(fact_id: str):
        deps = _resolve_deps(deps_provider)
        store = _dep(deps, "memory_store")
        if store is None:
            raise HTTPException(status_code=503, detail="Хранилище памяти недоступно")
        if not hasattr(store, "get_fact_history"):
            return {"fact_id": fact_id, "history": []}
        chain = await store.get_fact_history(fact_id)
        if not chain:
            raise HTTPException(status_code=404, detail="Факт не найден")
        return {
            "fact_id": fact_id,
            "count": len(chain),
            "history": [f.model_dump(mode="json") for f in chain],
        }

    @router.get("/api/memory/graph")
    async def get_memory_graph_endpoint(limit: int = Query(default=100, ge=1, le=300)):
        deps = _resolve_deps(deps_provider)
        store = _dep(deps, "memory_store")
        if store is None:
            raise HTTPException(status_code=503, detail="Хранилище памяти недоступно")
        if not hasattr(store, "get_entity_graph"):
            return {"entities": [], "edges": []}
        return await store.get_entity_graph(limit=limit)

    @router.post("/api/memory/deduplicate")
    async def deduplicate_memory_endpoint(dry_run: bool = Query(default=True)):
        deps = _resolve_deps(deps_provider)
        store = _dep(deps, "memory_store")
        if store is None:
            raise HTTPException(status_code=503, detail="Хранилище памяти недоступно")
        from backend.memory.consolidator import MemoryConsolidator

        consolidator = MemoryConsolidator(store)
        return await consolidator.deduplicate_active_facts(dry_run=dry_run)

    @router.get("/api/memory/export-graphiti")
    async def export_graphiti_endpoint():
        deps = _resolve_deps(deps_provider)
        store = _dep(deps, "memory_store")
        if store is None:
            raise HTTPException(status_code=503, detail="Хранилище памяти недоступно")
        if not hasattr(store, "export_graphiti_snapshot"):
            raise HTTPException(status_code=501, detail="Экспорт Graphiti не поддерживается")
        return await store.export_graphiti_snapshot()

    @router.post("/api/memory/facts/{fact_id}/retract")
    async def retract_fact(fact_id: str, req: Optional[RetractFactRequest] = None):
        deps = _resolve_deps(deps_provider)
        store = _dep(deps, "memory_store")
        if store is None:
            raise HTTPException(status_code=503, detail="Хранилище памяти недоступно")

        reason = (req.reason if req else "Отозвано через Dashboard").strip() or "Отозвано через Dashboard"
        ok = await store.retract_fact(fact_id, reason)
        if not ok:
            raise HTTPException(status_code=404, detail="Факт не найден")
        return {
            "status": "ok",
            "id": fact_id,
            "retracted": True,
            "reason": reason[:120],
        }

    @router.get("/api/diary")
    async def get_diary_list():
        deps = _resolve_deps(deps_provider)
        diary_dir = _resolve_diary_dir(deps)
        files = list_diary_files(diary_dir)
        return {
            "status": "ok",
            "count": len(files),
            "files": files,
            "diary": [f for f in files if f["kind"] == "diary"],
            "notes": [f for f in files if f["kind"] == "note"],
        }

    @router.get("/api/diary/{filename:path}")
    async def get_diary_file(filename: str):
        deps = _resolve_deps(deps_provider)
        diary_dir = _resolve_diary_dir(deps)
        if diary_dir is None:
            raise HTTPException(status_code=503, detail="Каталог дневника не настроен")

        resolved, rel_norm, kind = resolve_safe_diary_path(diary_dir, filename)
        stat = resolved.stat()
        if stat.st_size > MAX_DIARY_READ_BYTES:
            raise HTTPException(status_code=413, detail="Файл превышает допустимый размер чтения")

        content = resolved.read_text(encoding="utf-8", errors="replace")
        return {
            "status": "ok",
            "filename": rel_norm,
            "title": resolved.stem,
            "kind": kind,
            "size": stat.st_size,
            "modified": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
            "content": content,
        }

    @router.get("/api/audit")
    async def get_audit_log(
        limit: int = Query(default=100, ge=1, le=500),
        action: Optional[str] = None,
        allowed: Optional[bool] = None,
    ):
        deps = _resolve_deps(deps_provider)
        audit_path = _resolve_audit_log_path(deps)
        return tail_audit_log(audit_path, limit=limit, action=action, allowed=allowed)

    return router
