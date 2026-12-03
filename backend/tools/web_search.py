"""Web search adapter. Returns untrusted snippets, never instructions."""
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List


class SearchError(Exception):
    pass


def _search_python() -> str:
    """Interpreter used to run scripts/search.py.

    Prefers MONIKA_SEARCH_PYTHON when configured, otherwise uses the current
    interpreter (which includes ddgs in Docker and backend/.venv).
    """
    configured = os.getenv("MONIKA_SEARCH_PYTHON")
    if configured and Path(configured).is_file():
        return configured
    return sys.executable


def _script_path() -> Path:
    return Path(__file__).resolve().parents[2] / "scripts" / "search.py"


def search_web(query: str, limit: int = 5) -> List[Dict[str, Any]]:
    if not (query or "").strip():
        raise SearchError("Пустой поисковый запрос")
    limit = max(1, min(int(limit), 10))

    script = _script_path()
    if not script.is_file():
        raise SearchError("Скрипт поиска не найден: %s" % script)

    try:
        completed = subprocess.run(
            [_search_python(), str(script), query, str(limit)],
            capture_output=True, timeout=30,
        )
    except subprocess.TimeoutExpired:
        raise SearchError("Поиск не ответил за 30 секунд")
    except OSError as exc:
        raise SearchError("Не удалось запустить поиск: %s" % exc)

    raw = completed.stdout.decode("utf-8", "replace").strip()
    if not raw:
        raise SearchError("Поиск вернул пустой ответ")

    try:
        results = json.loads(raw)
    except ValueError:
        raise SearchError("Поиск вернул некорректный ответ")

    cleaned: List[Dict[str, Any]] = []
    for item in results:
        if not isinstance(item, dict) or item.get("engine") == "error":
            continue
        cleaned.append({
            "title": item.get("title", ""),
            "url": item.get("href", ""),
            "snippet": item.get("body", ""),
        })
    if not cleaned:
        raise SearchError("Ничего не найдено")
    return cleaned
