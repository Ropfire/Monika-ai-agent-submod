"""ProactiveDeliveryManager, CapabilityGateway (8KiB/64KiB), idempotency, tainting & AsyncOutbox."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
import heapq
import json
import logging
import re
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
import uuid

logger = logging.getLogger("monika.smarthome.delivery")

_PATH_OR_URL_RE = re.compile(
    r"(?:[A-Za-z]:\\[^\s\"']+|/[a-zA-Z0-9._-]+(?:/[a-zA-Z0-9._-]+)+|https?://[^\s)>\]\"']+)",
    flags=re.IGNORECASE,
)


def simplify_for_spoken_delivery(text: str, max_chars: int = 320) -> str:
    """Strip file paths, URLs, and raw JSON punctuation before TTS / MAS speech."""
    clean = (text or "").strip()
    if not clean:
        return ""
    clean = _PATH_OR_URL_RE.sub("", clean)
    clean = re.sub(r"[{}\[\]`*_]+", " ", clean)
    clean = re.sub(r"\s+", " ", clean).strip(" ,;:-")
    if len(clean) > max_chars:
        clean = clean[: max_chars - 1].rstrip(" ,;:-") + "…"
    return clean


@dataclass(order=True)
class DeliveryItem:
    sort_key: Tuple[int, float]
    item_id: str = field(compare=False)
    channel: str = field(compare=False)  # "smarthome" | "reminder" | "idle"
    summary: str = field(compare=False)
    spoken_hint: str = field(compare=False)
    coalesce_key: Optional[str] = field(default=None, compare=False)
    expires_mono: float = field(default=0.0, compare=False)
    metadata: Dict[str, Any] = field(default_factory=dict, compare=False)


class ProactiveDeliveryManager:
    """
    Priority + coalesce + TTL + playback-gated queue for proactive events (from N.E.K.O.).
    Prevents overlapping TTS speech and collapses repeated sensor flickers into one fresh item.
    """

    def __init__(self, *, voice_service: Optional[Any] = None, max_items: int = 32) -> None:
        self.voice_service = voice_service
        self.max_items = max(4, int(max_items))
        self._heap: List[DeliveryItem] = []
        self._coalesce_index: Dict[str, str] = {}  # coalesce_key -> active item_id
        self._live_ids: set[str] = set()
        self._playback_busy_until: float = 0.0

    def mark_playback_busy(self, duration_seconds: float = 8.0, *, now_mono: Optional[float] = None) -> None:
        now = time.monotonic() if now_mono is None else float(now_mono)
        self._playback_busy_until = max(self._playback_busy_until, now + max(0.0, float(duration_seconds)))

    def is_playback_busy(self, *, now_mono: Optional[float] = None) -> bool:
        now = time.monotonic() if now_mono is None else float(now_mono)
        if now < self._playback_busy_until:
            return True
        vs = self.voice_service
        if vs is not None:
            if getattr(vs, "is_playing", False) is True:
                return True
            cnt = getattr(vs, "_active_synth_count", 0)
            if isinstance(cnt, (int, float)) and not isinstance(cnt, bool) and cnt > 0:
                return True
        return False

    def enqueue(
        self,
        summary: str,
        *,
        channel: str = "smarthome",
        priority: int = 5,
        ttl_s: float = 1800.0,
        coalesce_key: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        now_mono: Optional[float] = None,
    ) -> str:
        now = time.monotonic() if now_mono is None else float(now_mono)
        clean_sum = (summary or "").strip()
        if not clean_sum:
            return ""
        if coalesce_key and coalesce_key in self._coalesce_index:
            old_id = self._coalesce_index.pop(coalesce_key)
            self._live_ids.discard(old_id)

        item_id = uuid.uuid4().hex[:12]
        item = DeliveryItem(
            sort_key=(-int(priority), now),
            item_id=item_id,
            channel=channel,
            summary=clean_sum[:400],
            spoken_hint=simplify_for_spoken_delivery(clean_sum),
            coalesce_key=coalesce_key,
            expires_mono=now + max(10.0, float(ttl_s)),
            metadata=dict(metadata or {}),
        )
        heapq.heappush(self._heap, item)
        self._live_ids.add(item_id)
        if coalesce_key:
            self._coalesce_index[coalesce_key] = item_id
        self._prune_overflow(now)
        return item_id

    def _prune_overflow(self, now: float) -> None:
        if len(self._live_ids) <= self.max_items and len(self._heap) <= self.max_items * 2:
            return
        kept: List[DeliveryItem] = []
        for item in self._heap:
            if item.item_id in self._live_ids and item.expires_mono > now:
                kept.append(item)
            elif item.coalesce_key and self._coalesce_index.get(item.coalesce_key) == item.item_id:
                self._coalesce_index.pop(item.coalesce_key, None)
                self._live_ids.discard(item.item_id)
        kept.sort(key=lambda it: it.sort_key)
        kept = kept[: self.max_items]
        self._live_ids = {it.item_id for it in kept}
        self._heap = kept
        heapq.heapify(self._heap)

    def pop_ready(self, *, now_mono: Optional[float] = None, respect_playback: bool = True) -> Optional[Dict[str, Any]]:
        now = time.monotonic() if now_mono is None else float(now_mono)
        if respect_playback and self.is_playback_busy(now_mono=now):
            return None
        while self._heap:
            item = heapq.heappop(self._heap)
            if item.item_id not in self._live_ids:
                continue
            self._live_ids.discard(item.item_id)
            if item.coalesce_key and self._coalesce_index.get(item.coalesce_key) == item.item_id:
                self._coalesce_index.pop(item.coalesce_key, None)
            if item.expires_mono <= now:
                continue
            return {
                "id": item.item_id,
                "channel": item.channel,
                "summary": item.summary,
                "spoken_hint": item.spoken_hint,
                "metadata": item.metadata,
            }
        return None

    def pending_count(self, *, now_mono: Optional[float] = None) -> int:
        now = time.monotonic() if now_mono is None else float(now_mono)
        return sum(1 for it in self._heap if it.item_id in self._live_ids and it.expires_mono > now)


class CapabilityGateway:
    """
    Constant-surface lazy tool gateway for Smart Home & external MCP adapters (from N.E.K.O.):
    - Bounds individual tool schemas to <= 8 KiB and total catalog to <= 64 KiB.
    - Deduplicates side-effect retries via `idempotency_key` LRU.
    - Marks untrusted external results with `tainted=True` so memory consolidation never silently
      promotes external MCP payloads as verified core facts.
    """

    MAX_TOOL_BYTES = 8 * 1024
    MAX_TOTAL_BYTES = 64 * 1024

    def __init__(self, *, idempotency_capacity: int = 128) -> None:
        self._tools: Dict[str, Dict[str, Any]] = {}
        self._handlers: Dict[str, Callable[[Dict[str, Any]], Any]] = {}
        self._external_flags: Dict[str, bool] = {}
        self._idempotency: "OrderedDict[str, Tuple[float, Dict[str, Any]]]" = OrderedDict()
        self._idempotency_cap = max(16, int(idempotency_capacity))

    def register(
        self,
        name: str,
        description: str,
        parameters: Dict[str, Any],
        handler: Callable[[Dict[str, Any]], Any],
        *,
        tainted_source: bool = False,
    ) -> bool:
        spec = {
            "name": name,
            "description": description[:240],
            "parameters": parameters,
        }
        encoded = json.dumps(spec, ensure_ascii=False).encode("utf-8")
        if len(encoded) > self.MAX_TOOL_BYTES:
            logger.warning("CapabilityGateway rejected '%s': schema %d > %d bytes", name, len(encoded), self.MAX_TOOL_BYTES)
            return False
        total = sum(len(json.dumps(s, ensure_ascii=False).encode("utf-8")) for k, s in self._tools.items() if k != name)
        if total + len(encoded) > self.MAX_TOTAL_BYTES:
            logger.warning("CapabilityGateway catalog full (%d + %d > %d)", total, len(encoded), self.MAX_TOTAL_BYTES)
            return False
        self._tools[name] = spec
        self._handlers[name] = handler
        self._external_flags[name] = bool(tainted_source)
        return True

    def search(self, query: str = "", limit: int = 8) -> List[Dict[str, Any]]:
        q = (query or "").strip().lower()
        items = list(self._tools.values())
        if q:
            items = [
                it for it in items
                if q in it["name"].lower() or q in it["description"].lower()
            ]
        return items[: max(1, min(int(limit), 20))]

    async def call(
        self,
        name: str,
        args: Optional[Dict[str, Any]] = None,
        *,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        handler = self._handlers.get(name)
        if handler is None:
            raise KeyError(f"Unknown capability: {name}")
        if idempotency_key:
            cached = self._idempotency.get(idempotency_key)
            if cached is not None:
                ts, result = cached
                if (time.monotonic() - ts) <= 300.0:
                    return {**result, "deduplicated": True}
                self._idempotency.pop(idempotency_key, None)

        res = handler(args or {})
        if hasattr(res, "__await__"):
            res = await res
        out = dict(res) if isinstance(res, dict) else {"result": res}
        if self._external_flags.get(name, False):
            out["tainted"] = True
        if idempotency_key:
            self._idempotency[idempotency_key] = (time.monotonic(), dict(out))
            self._idempotency.move_to_end(idempotency_key)
            while len(self._idempotency) > self._idempotency_cap:
                self._idempotency.popitem(last=False)
        return out


class AsyncOutbox:
    """Non-blocking background execution tracker with immutable `done`/`cancelled` states."""

    def __init__(self, max_entries: int = 64) -> None:
        self._items: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
        self._max = max(8, int(max_entries))

    def create(self, description: str) -> str:
        tid = uuid.uuid4().hex[:10]
        self._items[tid] = {
            "id": tid,
            "description": description[:160],
            "status": "queued",
            "result": None,
            "created_at": time.monotonic(),
        }
        self._items.move_to_end(tid)
        while len(self._items) > self._max:
            self._items.popitem(last=False)
        return tid

    def finish(self, tid: str, status: str, result: Any = None) -> bool:
        item = self._items.get(tid)
        if item is None or item["status"] in ("done", "cancelled"):
            return False
        if status not in ("done", "cancelled", "error"):
            status = "done"
        item["status"] = status
        item["result"] = result
        return True

    def get(self, tid: str) -> Optional[Dict[str, Any]]:
        item = self._items.get(tid)
        return dict(item) if item else None

    def unresolved_count(self) -> int:
        return sum(1 for it in self._items.values() if it["status"] == "queued")
