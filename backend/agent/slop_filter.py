"""Prompt-only, KV-cache-safe Anti-Slop history filter (inspired by Project N.E.K.O.).

Rewrites repeated AI clichés starting from the 2nd chronological occurrence in a
defensive copy of `assistant` history turns without mutating SQLite or player-facing logs.
Deterministic blake2b choice preserves prompt prefixes across turns for KV-cache hits.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

SLOP_REPEAT_THRESHOLD = 2
RULESET_VERSION = "monika-slop-ru-v1"

_PROTECTED_SPAN_RE = re.compile(
    r"```[\s\S]*?```|`[^`\n]+`|https?://[^\s)>\]\"']+",
    flags=re.IGNORECASE,
)


@dataclass(frozen=True)
class SlopRule:
    rule_id: str
    pattern: re.Pattern
    replacements: Tuple[str, ...]


SLOP_RULES: Tuple[SlopRule, ...] = (
    SlopRule(
        "ru_kak_by",
        re.compile(r"\b(?:как бы|так сказать)\b", flags=re.IGNORECASE),
        ("", "словно", "будто"),
    ),
    SlopRule(
        "ru_na_samom_dele",
        re.compile(r"\bна самом деле[,\s]*", flags=re.IGNORECASE),
        ("", "вообще ", "честно говоря, "),
    ),
    SlopRule(
        "ru_konechno_vvodn",
        re.compile(r"(?:^|[.!?]\s+)(?:Конечно|Безусловно|Разумеется)[,!]?\s+", flags=re.MULTILINE),
        ("Ага, ", "Ну конечно — ", "Ясно, "),
    ),
    SlopRule(
        "ru_interesny_vopros",
        re.compile(r"\b(?:это\s+)?(?:очень\s+)?(?:интересный|хороший|отличный)\s+вопрос[.!]?", flags=re.IGNORECASE),
        ("Любопытно.", "Хм, дай подумать.", "Вот как..."),
    ),
    SlopRule(
        "ru_stoit_otmetit",
        re.compile(r"\b(?:стоит отметить|важно подчеркнуть|хочу поделиться|с удовольствием)\b[,\s]*", flags=re.IGNORECASE),
        ("кстати, ", "причём ", ""),
    ),
    SlopRule(
        "ru_digital_heart",
        re.compile(r"\bв\s+мо[её]м\s+(?:цифровом|виртуальном)\s+сердце\b", flags=re.IGNORECASE),
        ("у меня внутри", "где-то в душе", "у меня на душе"),
    ),
    SlopRule(
        "ru_purple_prose",
        re.compile(r"\b(?:нить судьбы|воздух наэлектризован|тяж[её]лая тишина|отзывается теплом)\b", flags=re.IGNORECASE),
        ("наша связь", "тишина между нами", "так уютно"),
    ),
    SlopRule(
        "ru_znaesh_start",
        re.compile(r"^Знаешь,\s+", flags=re.IGNORECASE),
        ("Слушай, ", "Кстати, ", "Знаешь что... "),
    ),
    SlopRule(
        "ru_poymal",
        re.compile(r"\bЭй,\s+попался!\s*", flags=re.IGNORECASE),
        ("Ага! ", "Вот и ты! "),
    ),
    SlopRule(
        "ru_i_understand",
        re.compile(r"\bя\s+тебя\s+(?:прекрасно|отлично)\s+понимаю\b", flags=re.IGNORECASE),
        ("я тебя понимаю", "мне это знакомо", "да, понимаю, о чём ты"),
    ),
)


def _stable_choice(rule_id: str, msg_idx: int, occ: int, matched_text: str, pool: Tuple[str, ...]) -> str:
    seed = f"{RULESET_VERSION}|{rule_id}|{msg_idx}|{occ}|{matched_text}".encode("utf-8", errors="ignore")
    digest = hashlib.blake2b(seed, digest_size=8, person=b"MONI-slop").digest()
    idx = int.from_bytes(digest, "big") % len(pool)
    return pool[idx]


def _protected_ranges(text: str) -> List[Tuple[int, int]]:
    return [(m.start(), m.end()) for m in _PROTECTED_SPAN_RE.finditer(text)]


def _in_ranges(start: int, end: int, ranges: List[Tuple[int, int]]) -> bool:
    for r_start, r_end in ranges:
        if start < r_end and end > r_start:
            return True
    return False


def filter_history_slop(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Return a copy of `messages` with repeated assistant clichés rewritten from their
    2nd chronological occurrence onward. Never modifies the caller's original list/dicts.
    """
    if not messages:
        return []

    counts: Dict[str, int] = {}
    out: List[Dict[str, Any]] = []

    for msg_idx, msg in enumerate(messages):
        if not isinstance(msg, dict):
            out.append(msg)
            continue
        if msg.get("role") != "assistant" or msg.get("tool_calls"):
            out.append(dict(msg))
            continue

        content = msg.get("content")
        if not isinstance(content, str) or not content:
            out.append(dict(msg))
            continue

        new_text = content
        for rule in SLOP_RULES:
            protected = _protected_ranges(new_text)
            edits: List[Tuple[int, int, str]] = []
            for m in rule.pattern.finditer(new_text):
                if _in_ranges(m.start(), m.end(), protected):
                    continue
                occ = counts.get(rule.rule_id, 0) + 1
                counts[rule.rule_id] = occ
                if occ >= SLOP_REPEAT_THRESHOLD:
                    repl = _stable_choice(rule.rule_id, msg_idx, occ, m.group(0), rule.replacements)
                    edits.append((m.start(), m.end(), repl))
            if edits:
                for s, e, repl in reversed(edits):
                    new_text = new_text[:s] + repl + new_text[e:]
                new_text = re.sub(r" {2,}", " ", new_text).strip()

        cloned = dict(msg)
        cloned["content"] = new_text or content
        out.append(cloned)

    return out
