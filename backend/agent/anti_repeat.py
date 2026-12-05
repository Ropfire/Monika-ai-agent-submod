"""Dual-Window BM25 Anti-Repeat + Unanswered Proactive Repeat Detector (from Project N.E.K.O.).

- BG window (100 recent outputs): provides stable IDF weights so filler words score ~0
  and rare topical words spike.
- FG window (trailing 5 outputs within 600s TTL): prevents idle deadlocks when drafts are dropped.
- Thresholds: score > 8.0 -> regen once with avoid_terms; > 16.0 -> drop delivery.
"""
from __future__ import annotations

import math
import re
import time
from collections import Counter, deque
from difflib import SequenceMatcher
from typing import Any, Deque, Dict, List, Optional, Tuple

STOP_WORDS = frozenset({
    "что", "как", "это", "все", "всё", "так", "вот", "уже", "еще", "ещё", "или", "если",
    "для", "про", "при", "над", "под", "без", "меня", "тебя", "мне", "тебе", "нас", "вас",
    "мой", "твой", "наш", "ваш", "тут", "там", "где", "когда", "очень", "просто", "кстати",
    "моника", "привет", "слушай", "знаешь", "кажется", "наверное", "давай", "сегодня",
})

BG_WINDOW = 100
FG_WINDOW = 5
FG_TTL_SECONDS = 600.0
REGEN_THRESHOLD = 8.0
DROP_THRESHOLD = 16.0


def _tokenize(text: str) -> List[str]:
    words = re.findall(r"[a-zA-Zа-яА-ЯёЁ0-9]{3,}", (text or "").lower())
    return [w for w in words if w not in STOP_WORDS]


class ProactiveAntiRepeat:
    """Rolling dual-window BM25 scorer with TTL-gated foreground and preemption check."""

    def __init__(
        self,
        *,
        bg_window: int = BG_WINDOW,
        fg_window: int = FG_WINDOW,
        fg_ttl_seconds: float = FG_TTL_SECONDS,
        regen_threshold: float = REGEN_THRESHOLD,
        drop_threshold: float = DROP_THRESHOLD,
    ) -> None:
        self.fg_window = max(1, int(fg_window))
        self.fg_ttl_seconds = max(30.0, float(fg_ttl_seconds))
        self.regen_threshold = float(regen_threshold)
        self.drop_threshold = float(drop_threshold)
        self._corpus: Deque[Tuple[float, List[str], str]] = deque(maxlen=max(10, int(bg_window)))
        self.last_user_engagement_mono: float = 0.0

    def record_user_engagement(self, now_mono: Optional[float] = None) -> None:
        self.last_user_engagement_mono = time.monotonic() if now_mono is None else float(now_mono)

    def record_output(self, text: str, now_mono: Optional[float] = None) -> None:
        tokens = _tokenize(text)
        if len(tokens) < 4:
            return
        now = time.monotonic() if now_mono is None else float(now_mono)
        self._corpus.append((now, tokens, (text or "")[:320]))

    def seed_from_past_topics(self, past_topics: List[Dict[str, Any]], now_mono: Optional[float] = None) -> None:
        if self._corpus or not past_topics:
            return
        now = time.monotonic() if now_mono is None else float(now_mono)
        # Seed BG only (timestamp older than FG TTL so startup doesn't falsely block fresh turns).
        old_ts = now - self.fg_ttl_seconds - 60.0
        for item in past_topics[-BG_WINDOW:]:
            txt = str(item.get("response_preview") or item.get("topic_summary") or "")
            tokens = _tokenize(txt)
            if len(tokens) >= 4:
                self._corpus.append((old_ts, tokens, txt[:320]))

    def score_draft(self, draft: str, now_mono: Optional[float] = None) -> Dict[str, Any]:
        now = time.monotonic() if now_mono is None else float(now_mono)
        q_tokens = _tokenize(draft)
        if len(q_tokens) < 4 or not self._corpus:
            return {"score": 0.0, "action": "ok", "avoid_terms": []}

        fg_entries = [
            entry for entry in list(self._corpus)[-self.fg_window:]
            if (now - entry[0]) <= self.fg_ttl_seconds
        ]
        if not fg_entries:
            return {"score": 0.0, "action": "ok", "avoid_terms": []}

        bg_docs = [entry[1] for entry in self._corpus]
        n_docs = len(bg_docs)
        avg_dl = sum(len(d) for d in bg_docs) / max(1, n_docs)

        unique_q = list(dict.fromkeys(q_tokens))
        df: Dict[str, int] = {}
        for term in unique_q:
            df[term] = sum(1 for d in bg_docs if term in d)

        k1 = 1.5
        b = 0.75
        term_scores: Dict[str, float] = {}
        total_score = 0.0

        for term in unique_q:
            idf = math.log((n_docs - df[term] + 0.5) / (df[term] + 0.5) + 1.0)
            term_bm25 = 0.0
            for _, doc_tokens, _ in fg_entries:
                tf = Counter(doc_tokens).get(term, 0)
                if tf <= 0:
                    continue
                dl = len(doc_tokens)
                denom = tf + k1 * (1.0 - b + b * (dl / max(1.0, avg_dl)))
                term_bm25 += idf * ((tf * (k1 + 1.0)) / denom)
            term_scores[term] = term_bm25
            total_score += term_bm25

        ranked_terms = sorted(term_scores.items(), key=lambda kv: kv[1], reverse=True)
        avoid_terms = [t for t, sc in ranked_terms[:6] if sc > 0.5]

        action = "ok"
        if total_score >= self.drop_threshold:
            action = "drop"
        elif total_score >= self.regen_threshold:
            action = "regen"

        return {
            "score": round(total_score, 3),
            "action": action,
            "avoid_terms": avoid_terms,
        }

    @staticmethod
    def is_unanswered_repeat(
        draft: str,
        recent_proactive: List[Dict[str, Any]],
        *,
        threshold: float = 0.85,
        min_matches: int = 2,
    ) -> bool:
        """Detect recurring ignored proactive outputs over a 24h window."""
        clean = " ".join(_tokenize(draft))
        if len(clean) < 12 or not recent_proactive:
            return False
        matches = 0
        for item in recent_proactive[-64:]:
            if item.get("await_input"):
                prev = " ".join(_tokenize(str(item.get("response_preview") or item.get("topic_summary") or "")))
                if not prev:
                    continue
                ratio = SequenceMatcher(None, clean, prev).ratio()
                if ratio >= threshold:
                    matches += 1
                    if matches >= min_matches:
                        return True
        return False
