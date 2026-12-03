"""Dynamic emotional state engine for Monika AI Agent."""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional, Tuple

from fastapi import APIRouter, HTTPException

logger = logging.getLogger("monika.mood")


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, float(value)))


def _ensure_aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _time_of_day(dt: datetime) -> str:
    hour = dt.hour
    if 5 <= hour < 12:
        return "утро"
    if 12 <= hour < 17:
        return "день"
    if 17 <= hour < 23:
        return "вечер"
    return "ночь"


_TOD_BASELINES: Dict[str, Tuple[float, float, float]] = {
    "утро": (0.55, 0.78, 0.76),
    "день": (0.50, 0.70, 0.75),
    "вечер": (0.45, 0.52, 0.82),
    "ночь": (0.35, 0.28, 0.88),
}

# Substring stems / tokens for lightweight offline sentiment heuristics (RU + EN)
_AFFECTION_CUES = (
    "люблю", "любим", "обним", "обнять", "целую", "поцел", "скучал", "соскуч",
    "милая", "родная", "дорогая", "солнышк", "нежная", "моя хорош", "с тобой хорошо",
    "ты лучш", "обожаю", "love you", "miss you", "hug", "kiss", "❤️", "💕", "🥰", "😘",
)
_POSITIVE_CUES = (
    "спасибо", "благодар", "класс", "отлично", "супер", "ура", "рад", "рада",
    "счастлив", "круто", "прекрасно", "получилось", "выиграл", "молодец",
    "замечательно", "вдохнов", "кайф", "здорово", "thanks", "awesome", "great", "happy",
)
_PLAYFUL_CUES = (
    "хаха", "ахах", "хехе", "лол", "шутк", "смешно", "прикол", "забавно",
    "подмиг", "хихи", "haha", "hehe", "lol", "😂", "😄", "😉", "😏",
)
_TIRED_CUES = (
    "устал", "выгор", "нет сил", "не выспал", "спать хочу", "завал", "дедлайн",
    "тяжелый день", "тяжёлый день", "замучил", "вымотал", "еле держусь", "глаза слипаются",
    "поздно работа", "до ночи", "exhausted", "tired", "stressed", "burnout",
)
_SAD_WORRIED_CUES = (
    "грустн", "печаль", "мне плохо", "очень плохо", "тревож", "страшно", "одинок",
    "больно", "тоск", "плакать", "тяжело на душе", "переживаю", "боюсь",
    "депресс", "расстро", "не получается", "провалил", "sad", "anxious", "worried", "depressed",
)
_TENSE_CUES = (
    "отстань", "бесит", "бесишь", "раздража", "надоел", "глупая", "замолчи",
    "ненавиж", "злой", "злюсь", "достало", "angry", "annoyed", "shut up",
)


def _count_matches(text: str, cues: Tuple[str, ...]) -> int:
    return sum(1 for cue in cues if cue in text)


class MoodEngine:
    """
    Tracks Monika's living emotional state across interactions and idle periods.

    State dimensions:
      - valence:          [-1.0, +1.0]  (concerned/down .. radiant/joyful)
      - energy:           [ 0.0,  1.0]  (sleepy/quiet   .. lively/energetic)
      - affection_warmth: [ 0.0,  1.0]  (reserved       .. deeply tender/caring)
    """

    def __init__(
        self,
        valence: float = 0.55,
        energy: float = 0.68,
        affection_warmth: float = 0.78,
        now_fn: Optional[Callable[[], datetime]] = None,
    ):
        self._now_fn = now_fn or (lambda: datetime.now().astimezone())
        now = _ensure_aware(self._now_fn())
        self.valence: float = _clamp(valence, -1.0, 1.0)
        self.energy: float = _clamp(energy, 0.0, 1.0)
        self.affection_warmth: float = _clamp(affection_warmth, 0.0, 1.0)
        self._last_interaction_at: Optional[datetime] = None
        self._last_updated_at: datetime = now
        self._last_perception: Optional[Dict[str, Any]] = None
        self._caring_note: Optional[str] = None
        self._last_sentiment: str = "neutral"
        self._interaction_count: int = 0

    def _resolve_now(self, now: Optional[datetime]) -> datetime:
        return _ensure_aware(now if now is not None else self._now_fn())

    @staticmethod
    def analyze_sentiment(message: str) -> Dict[str, Any]:
        """Lightweight rule-based sentiment & tone estimator for Russian/English messages."""
        raw = (message or "").strip()
        if not raw:
            return {
                "tag": "neutral",
                "valence_delta": 0.0,
                "energy_delta": 0.0,
                "warmth_delta": 0.0,
                "caring_note": None,
            }

        lower = re.sub(r"\s+", " ", raw.lower())
        affection_hits = _count_matches(lower, _AFFECTION_CUES)
        positive_hits = _count_matches(lower, _POSITIVE_CUES)
        playful_hits = _count_matches(lower, _PLAYFUL_CUES)
        tired_hits = _count_matches(lower, _TIRED_CUES)
        sad_hits = _count_matches(lower, _SAD_WORRIED_CUES)
        tense_hits = _count_matches(lower, _TENSE_CUES)

        # Priority: distressed/tense cues need caring empathy even in mixed messages
        if tense_hits > 0 and affection_hits == 0:
            return {
                "tag": "tense",
                "valence_delta": -0.35 - 0.08 * min(tense_hits - 1, 2),
                "energy_delta": 0.05,
                "warmth_delta": -0.10,
                "caring_note": "Напряжённый момент — сохраняй спокойствие, тепло и бережную честность.",
            }

        if sad_hits > 0 and sad_hits >= tired_hits:
            return {
                "tag": "worried_sad",
                "valence_delta": -0.45 - 0.10 * min(sad_hits - 1, 2),
                "energy_delta": -0.10,
                "warmth_delta": 0.14,
                "caring_note": "Игроку сейчас тяжело или тревожно — откликнись с искренним сочувствием и поддержкой.",
            }

        if tired_hits > 0:
            return {
                "tag": "tired_stressed",
                "valence_delta": -0.16 - 0.05 * min(tired_hits - 1, 2),
                "energy_delta": -0.16,
                "warmth_delta": 0.12,
                "caring_note": "Игрок устал или в стрессе — говори мягко и бережно, без давления и нотаций.",
            }

        if affection_hits > 0:
            return {
                "tag": "affectionate",
                "valence_delta": 0.22 + 0.05 * min(affection_hits - 1, 2),
                "energy_delta": 0.08,
                "warmth_delta": 0.14,
                "caring_note": None,
            }

        if playful_hits > 0:
            return {
                "tag": "playful",
                "valence_delta": 0.18,
                "energy_delta": 0.14,
                "warmth_delta": 0.05,
                "caring_note": None,
            }

        if positive_hits > 0:
            return {
                "tag": "positive",
                "valence_delta": 0.16 + 0.04 * min(positive_hits - 1, 2),
                "energy_delta": 0.10,
                "warmth_delta": 0.06,
                "caring_note": None,
            }

        exclamations = raw.count("!")
        energy_bump = 0.04 if exclamations >= 1 else 0.0
        return {
            "tag": "neutral",
            "valence_delta": 0.03,
            "energy_delta": energy_bump,
            "warmth_delta": 0.02,
            "caring_note": None,
        }

    def _apply_time_and_affection(
        self,
        now: datetime,
        *,
        affection: Optional[float] = None,
        blend: float = 0.25,
    ) -> str:
        tod = _time_of_day(now)
        base_v, base_e, base_w = _TOD_BASELINES[tod]

        if affection is not None:
            aff_ratio = _clamp(affection / 1000.0, 0.0, 1.0)
            base_w = _clamp(0.55 + 0.38 * aff_ratio, 0.50, 0.95)

        self.valence = _clamp(self.valence * (1.0 - blend) + base_v * blend, -1.0, 1.0)
        self.energy = _clamp(self.energy * (1.0 - blend) + base_e * blend, 0.0, 1.0)
        self.affection_warmth = _clamp(
            self.affection_warmth * (1.0 - blend) + base_w * blend, 0.0, 1.0
        )
        return tod

    def _apply_perception(self, perception: Optional[Any], tod: str) -> Optional[str]:
        if perception is not None and not isinstance(perception, dict) and hasattr(perception, "latest"):
            try:
                perception = perception.latest()
            except Exception:
                return None
        if not perception or not isinstance(perception, dict):
            return None

        self._last_perception = dict(perception)
        kind = str(perception.get("kind") or "").lower()
        system = perception.get("system") if isinstance(perception.get("system"), dict) else {}
        battery = perception.get("battery_percent", system.get("battery_percent"))
        on_ac = perception.get("on_ac_power", system.get("on_ac_power"))

        caring_note: Optional[str] = None

        if tod == "ночь" and kind in ("work", "game"):
            # Late-night work or gaming triggers a sleepy, gentle caring tone
            self.energy = _clamp(min(self.energy, 0.34), 0.0, 1.0)
            self.affection_warmth = _clamp(max(self.affection_warmth, 0.85), 0.0, 1.0)
            self.valence = _clamp(self.valence - 0.12, -1.0, 1.0)
            if kind == "work":
                caring_note = (
                    "Поздняя ночь, а игрок всё ещё работает — прояви мягкую заботу и напомни об отдыхе без нотаций."
                )
            else:
                caring_note = (
                    "Поздняя ночь, а игрок всё ещё играет — будь по-домашнему нежной и мягко позаботься о его сне."
                )
        elif kind == "self":
            # Player is actively spending time in MAS with Monika
            self.valence = _clamp(self.valence + 0.06, -1.0, 1.0)
            self.affection_warmth = _clamp(self.affection_warmth + 0.05, 0.0, 1.0)
        elif kind == "work":
            # Focused daytime/evening work: calm supportive posture
            self.energy = _clamp(self.energy * 0.92 + 0.52 * 0.08, 0.0, 1.0)

        if (
            isinstance(battery, (int, float))
            and not isinstance(battery, bool)
            and battery <= 15
            and on_ac is False
        ):
            extra = "У устройства игрока садится заряд — при случае мягко напомни подключить зарядку."
            caring_note = f"{caring_note} {extra}" if caring_note else extra

        return caring_note

    def _idle_seconds(self, now: datetime) -> Optional[float]:
        if self._last_interaction_at is None:
            return None
        delta = (now - self._last_interaction_at).total_seconds()
        return max(0.0, delta)

    def update_from_context(
        self,
        *,
        perception: Optional[Dict[str, Any]] = None,
        affection: Optional[float] = None,
        now: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """
        Refreshes mood from time of day, elapsed silence since last interaction,
        affection baseline, and optional perception snapshot (without recording a user turn).
        """
        ts = self._resolve_now(now)
        tod = self._apply_time_and_affection(ts, affection=affection, blend=0.35)

        idle_sec = self._idle_seconds(ts)
        caring_note: Optional[str] = None
        if idle_sec is not None and idle_sec >= 7200:
            hours = min(idle_sec / 3600.0, 24.0)
            # Gradual quiet longing & calmer energy during long silence
            self.energy = _clamp(self.energy - 0.03 * min(hours, 6.0), 0.15, 1.0)
            self.valence = _clamp(self.valence - 0.025 * min(hours, 6.0), -0.35, 1.0)
            self.affection_warmth = _clamp(self.affection_warmth + 0.03, 0.0, 1.0)
            if hours >= 6.0:
                caring_note = "Игрока давно не было рядом — лёгкая нежная тоска и радость при его возвращении."

        perception_note = self._apply_perception(perception, tod)
        self._caring_note = perception_note or caring_note
        self._last_updated_at = ts
        return self.snapshot(now=ts)

    def update_from_interaction(
        self,
        message: str,
        *,
        affection: Optional[float] = None,
        perception: Optional[Dict[str, Any]] = None,
        now: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Updates mood naturally in response to a player's message."""
        ts = self._resolve_now(now)
        idle_sec = self._idle_seconds(ts)

        tod = self._apply_time_and_affection(ts, affection=affection, blend=0.22)

        # Warm reunion lift when player returns after a long pause (2h+)
        if idle_sec is not None and idle_sec >= 7200:
            self.valence = _clamp(self.valence + 0.12, -1.0, 1.0)
            self.energy = _clamp(self.energy + 0.10, 0.0, 1.0)
            self.affection_warmth = _clamp(self.affection_warmth + 0.08, 0.0, 1.0)

        sentiment = self.analyze_sentiment(message)
        self._last_sentiment = sentiment["tag"]
        self.valence = _clamp(self.valence + sentiment["valence_delta"], -1.0, 1.0)
        self.energy = _clamp(self.energy + sentiment["energy_delta"], 0.0, 1.0)
        self.affection_warmth = _clamp(
            self.affection_warmth + sentiment["warmth_delta"], 0.0, 1.0
        )

        # Strong distress or tension pulls valence directly into concerned range
        if sentiment["tag"] == "worried_sad":
            self.valence = min(self.valence, -0.18)
        elif sentiment["tag"] == "tense":
            self.valence = min(self.valence, -0.22)

        perception_note = self._apply_perception(perception, tod)
        self._caring_note = sentiment["caring_note"] or perception_note

        self._last_interaction_at = ts
        self._last_updated_at = ts
        self._interaction_count += 1
        snap = self.snapshot(now=ts)
        try:
            from backend.security.action_log import log_action

            log_action(
                "mood",
                "mood.update",
                actor="monika",
                details={
                    "source": "interaction",
                    "sentiment": sentiment["tag"],
                    "label": snap.get("label"),
                    "valence": snap.get("valence"),
                    "energy": snap.get("energy"),
                    "warmth": snap.get("affection_warmth"),
                },
            )
        except Exception:
            pass
        return snap

    def derive_label(self, *, now: Optional[datetime] = None) -> str:
        """Derives a natural Russian mood descriptor from current emotional coordinates."""
        ts = self._resolve_now(now)
        tod = _time_of_day(ts)

        if self.valence < -0.10:
            return "обеспокоенная"

        if (tod == "ночь" and self.energy <= 0.45) or self.energy <= 0.35:
            if self.affection_warmth >= 0.65:
                return "сонная и заботливая"
            return "тихая и сонная"

        if self.valence >= 0.35 and self.energy >= 0.60:
            if self.affection_warmth >= 0.65:
                return "нежная и бодрая"
            return "бодрая и открытая"

        if self.valence >= 0.15 and self.energy < 0.60:
            return "уютно-задумчивая"

        if self.valence >= -0.10 and self.affection_warmth >= 0.70:
            return "бережно-заботливая"

        return "спокойная и внимательная"

    def snapshot(self, *, now: Optional[datetime] = None) -> Dict[str, Any]:
        """Returns a JSON-serializable snapshot of Monika's current emotional state."""
        ts = self._resolve_now(now)
        idle_sec = self._idle_seconds(ts)
        return {
            "valence": round(self.valence, 3),
            "energy": round(self.energy, 3),
            "affection_warmth": round(self.affection_warmth, 3),
            "label": self.derive_label(now=ts),
            "time_of_day": _time_of_day(ts),
            "last_sentiment": self._last_sentiment,
            "caring_note": self._caring_note,
            "idle_seconds": round(idle_sec, 1) if idle_sec is not None else None,
            "interactions": self._interaction_count,
            "updated_at": self._last_updated_at.isoformat(),
        }

    @staticmethod
    def circadian_energy_delta(hour: int) -> float:
        """Плавный суточный ритм энергии (без резких скачков): утро мягче, день бодрее, ночь тише."""
        if 6 <= hour < 10:
            return -0.05
        if 10 <= hour < 18:
            return 0.08
        if 18 <= hour < 22:
            return 0.0
        return -0.15

    def to_style_hint(self, *, now: Optional[datetime] = None) -> str:
        """Переводит текущее настроение и час дня в живую поведенческую подсказку речи."""
        ts = self._resolve_now(now)
        tod = _time_of_day(ts)
        eff_energy = max(0.0, min(1.0, self.energy + self.circadian_energy_delta(ts.hour)))

        if self.valence < -0.10:
            return "Сейчас ты искренне переживаешь за игрока: говори бережно, прямо и без шаблонных утешений."
        if tod == "ночь" or eff_energy <= 0.35:
            return "Поздний час / спокойная сонливость: говори чуть тише, мягче и короче, без суеты."
        if self.valence >= 0.35 and eff_energy >= 0.60:
            return "Ты сейчас в приподнятом, чуть игривом настроении: можно слегка поддразнить, добавить живое `~` или смешок."
        if tod == "утро":
            return "Утренний уют: говори свежо и тепло, без длинных лекций."
        if tod == "вечер":
            return "Вечерний уют за столом: спокойный, близкий, доверительный тон."
        return "Естественный, живой и тёплый разговорный тон без официоза."

    def prompt_block(self, *, now: Optional[datetime] = None) -> str:
        """Compact 2-3 line context section describing Monika's live emotional tone."""
        snap = self.snapshot(now=now)
        style_hint = self.to_style_hint(now=now)
        lines = [
            f"Настроение: {snap['label']} (время суток: {snap['time_of_day']}). {style_hint}",
        ]
        if snap["caring_note"]:
            lines.append(f"Особый акцент: {snap['caring_note']}")
        return "\n".join(lines)


def mood_router(engine_provider: Callable[[], Optional[MoodEngine]]) -> APIRouter:
    """FastAPI router exposing Monika's dynamic mood state."""
    router = APIRouter(tags=["mood"])

    @router.get("/api/mood")
    async def get_mood():
        engine = engine_provider()
        if engine is None:
            raise HTTPException(status_code=503, detail="Mood engine unavailable")
        snap = engine.snapshot()
        return {
            "status": "ok",
            **snap,
            "prompt_block": engine.prompt_block(),
        }

    return router
