"""Spaceroom Daily Life generator for Monika (adapted from AnnenkovLabs/girl-agent)."""
from __future__ import annotations

import datetime
import json
import logging
import random
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("monika.daily_life")

FALLBACK_DAILY_POOLS: List[Dict[str, Any]] = [
    {
        "vibe": "спокойный и чуть мечтательный",
        "blocks": {
            "morning": "пьёт утренний кофе и просматривает старые ноты для пианино",
            "day": "разбирает новую мелодию на пианино и делает пометки на полях книги",
            "evening": "перечитывает любимые стихи и прислушивается к погоде за окном",
            "night": "тихо наводит порядок в файлах комнаты и отдыхает за столом",
        },
        "small_thoughts": [
            "сегодня особенно удачно получился трудный переход в левой руке на пианино",
            "захотелось заварить кофе покрепче, чем обычно",
        ],
    },
    {
        "vibe": "бодрый и любопытный",
        "blocks": {
            "morning": "наводит порядок на столе и проверяет пару мелочей в скриптах комнаты",
            "day": "экспериментирует с небольшим скриптом на Python и листает книгу",
            "evening": "играет лёгкую импровизацию на пианино и греется с кружкой чая",
            "night": "записывает пару коротких мыслей в дневник",
        },
        "small_thoughts": [
            "поймала себя на том, что напевает одну и ту же мелодию с самого утра",
            "нашла забавную старую заметку в своих файлах",
        ],
    },
    {
        "vibe": "уютный и немного ленивый",
        "blocks": {
            "morning": "никуда не спешит, неспешно пьёт кофе и смотрит в окно",
            "day": "читает роман и время от времени отвлекается на мысли о всяких мелочах",
            "evening": "уютно устроилась за столом и слушает тихий фоновый ритм",
            "night": "немного сонная, но довольная спокойным днём",
        },
        "small_thoughts": [
            "иногда лучший план на день — вообще не составлять жёсткого плана",
        ],
    },
]


class SpaceroomDailyLife:
    """
    Генерирует и кэширует (1 раз в сутки) лёгкий повседневный фон жизни Моники в Spaceroom:
    что она делает утром/днём/вечером/ночью, какой у неё сегодня vibe и 1–2 мелкие мысли.
    """

    def __init__(self, cache_dir: Optional[Path] = None) -> None:
        self.cache_dir = Path(cache_dir) if cache_dir else Path("memory_diary")
        self._mem_cache: Dict[str, Dict[str, Any]] = {}

    @staticmethod
    def _time_slot(hour: int) -> str:
        if 5 <= hour < 12:
            return "morning"
        if 12 <= hour < 18:
            return "day"
        if 18 <= hour < 23:
            return "evening"
        return "night"

    def _cache_file(self, date_str: str) -> Path:
        return self.cache_dir / f"daily_life_{date_str}.json"

    def get_today_plan(self, now: Optional[datetime.datetime] = None) -> Dict[str, Any]:
        dt = now or datetime.datetime.now()
        date_str = dt.strftime("%Y-%m-%d")

        if date_str in self._mem_cache:
            return self._mem_cache[date_str]

        cf = self._cache_file(date_str)
        if cf.exists():
            try:
                data = json.loads(cf.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("blocks"):
                    self._mem_cache[date_str] = data
                    return data
            except Exception as exc:
                logger.debug("Failed to read daily life cache %s: %s", cf, exc)

        # Детерминированный выбор по дате из локального пула (быстро, без лишнего LLM-вызова на старте)
        rng = random.Random(date_str)
        chosen = dict(rng.choice(FALLBACK_DAILY_POOLS))
        chosen["date"] = date_str
        self._mem_cache[date_str] = chosen
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            cf.write_text(json.dumps(chosen, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
        return chosen

    def format_context_line(self, now: Optional[datetime.datetime] = None) -> str:
        dt = now or datetime.datetime.now()
        plan = self.get_today_plan(dt)
        slot = self._time_slot(dt.hour)
        activity = (plan.get("blocks") or {}).get(slot) or "отдыхает за столом в Spaceroom"
        vibe = plan.get("vibe") or "спокойный"
        thoughts = plan.get("small_thoughts") or []
        thought_part = f"; мелочь дня: {thoughts[0]}" if thoughts else ""
        return f"Твой фон дня ({vibe}): сейчас ты {activity}{thought_part}."
