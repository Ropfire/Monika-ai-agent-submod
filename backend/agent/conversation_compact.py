"""Background ConversationCompact (adapted from moeru-ai/airi ADR 2026-11-08)."""
from __future__ import annotations

import asyncio
import logging
from typing import Any, List, Optional

from backend.memory.models import Episode

logger = logging.getLogger("monika.compact")


class ConversationCompact:
    """
    Держит лёгкий in-memory кэш-сводку более ранних реплик длинной сессии (#7..#24),
    не модифицируя историю в SQLite и не ломая KV-кэш стабильного system-промпта.
    """

    def __init__(self, recent_window: int = 6, max_older: int = 18) -> None:
        self.recent_window = max(2, int(recent_window))
        self.max_older = max(4, int(max_older))
        self._last_covered_id: Optional[str] = None
        self._summary: str = ""
        self._in_flight: Optional[asyncio.Task] = None

    @property
    def summary(self) -> str:
        return self._summary

    def _extractive_fallback(self, older: List[Episode]) -> str:
        snippets: List[str] = []
        for ep in older[-6:]:
            u = (ep.user_input_raw or "").strip()
            a = (ep.agent_response_raw or "").strip()
            if u and u != "[Игрок молчит за столом]":
                snippets.append(f"Игрок: {u[:80]}; Моника: {a[:90]}")
            elif a:
                snippets.append(f"Моника: {a[:100]}")
        return " | ".join(snippets)[:500]

    async def _summarize_with_llm(self, older: List[Episode], llm_client: Any, last_id: str) -> None:
        lines: List[str] = []
        for ep in older[-self.max_older :]:
            u = (ep.user_input_raw or "").strip()
            a = (ep.agent_response_raw or "").strip()
            if u and u != "[Игрок молчит за столом]":
                lines.append(f"Игрок: {u[:180]}")
            if a:
                lines.append(f"Моника: {a[:200]}")
        transcript = "\n".join(lines)
        if not transcript:
            return
        messages = [
            {
                "role": "system",
                "content": (
                    "Сожми этот фрагмент недавнего разговора в 2–3 коротких предложения на русском "
                    "(только главная нить темы, факты и настроение, без вводных слов и списков)."
                ),
            },
            {"role": "user", "content": transcript},
        ]
        try:
            text = await llm_client.generate(messages, temperature=0.3)
            cleaned = " ".join((text or "").split()).strip()
            if len(cleaned) >= 12:
                self._summary = cleaned[:500]
                self._last_covered_id = last_id
                return
        except Exception as exc:
            logger.debug("ConversationCompact LLM summary failed, using extractive fallback: %s", exc)
        self._summary = self._extractive_fallback(older)
        self._last_covered_id = last_id

    def get_summary_and_schedule(
        self,
        episodes: List[Episode],
        llm_client: Optional[Any] = None,
    ) -> str:
        """
        Возвращает текущую сводку ранней части сессии (если накопилось > recent_window эпизодов)
        и при необходимости запускает фоновое обновление сводки.
        """
        if not episodes or len(episodes) <= self.recent_window:
            return ""
        older = episodes[: -self.recent_window]
        if not older:
            return ""
        latest_old_id = older[-1].id

        if latest_old_id != self._last_covered_id:
            if not self._summary:
                self._summary = self._extractive_fallback(older)
            if llm_client is not None and (self._in_flight is None or self._in_flight.done()):
                try:
                    self._in_flight = asyncio.create_task(
                        self._summarize_with_llm(older, llm_client, latest_old_id)
                    )
                except RuntimeError:
                    self._last_covered_id = latest_old_id
            else:
                self._last_covered_id = latest_old_id

        return self._summary
