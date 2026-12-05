"""Input-history projection guard for screen comments (from Project N.E.K.O.).

Prevents LLM self-imitation of repetitive screen-narration prefixes across turns and
strips `vision`-channel items from the recent proactive topics block so Monika never
hallucinates about windows that closed 20 minutes ago.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

_SCREEN_LABEL_PREFIX_RE = re.compile(
    r"^\s*(?:\[(?:На экране|Экран|Screen|Vision)[^\]]*\]|/(?:экран|screen)/|(?:Смотрю на экран|Вижу на экране|На тво[её]м экране)\s*[:—-]\s*)",
    flags=re.IGNORECASE,
)

_SCREEN_SEED_MARKERS = ("screen", "vision", "экран", "vlm")


def strip_screen_comment_labels(text: str) -> str:
    if not text:
        return text
    cleaned = _SCREEN_LABEL_PREFIX_RE.sub("", text).strip()
    return cleaned if cleaned else "…"


def project_screen_history(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Return a request-only copy of `messages` with leading screen-comment labels stripped."""
    if not messages:
        return []
    projected: List[Dict[str, Any]] = []
    for msg in messages:
        if not isinstance(msg, dict):
            projected.append(msg)
            continue
        if msg.get("role") == "assistant" and isinstance(msg.get("content"), str) and not msg.get("tool_calls"):
            cloned = dict(msg)
            cloned["content"] = strip_screen_comment_labels(msg["content"])
            projected.append(cloned)
        else:
            projected.append(dict(msg))
    return projected


def filter_proactive_topics_for_prompt(past_topics: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Exclude stale `vision`/`screen` proactive turns from recent-topics injection."""
    if not past_topics:
        return []
    filtered: List[Dict[str, Any]] = []
    for item in past_topics:
        if not isinstance(item, dict):
            continue
        cat = str(item.get("seed_category") or "").lower()
        if any(marker in cat for marker in _SCREEN_SEED_MARKERS):
            continue
        filtered.append(item)
    return filtered
