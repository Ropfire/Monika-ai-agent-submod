"""Unit tests for Monika's Dynamic Mood Engine (backend/agent/mood_engine.py)."""
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.agent.mood_engine import MoodEngine, mood_router


def _dt(hour: int, minute: int = 0, day: int = 24) -> datetime:
    return datetime(2026, 11, day, hour, minute, tzinfo=timezone.utc)


def test_initial_values_are_clamped_and_snapshot_is_complete():
    engine = MoodEngine(valence=2.5, energy=-0.5, affection_warmth=5.0, now_fn=lambda: _dt(10))
    snap = engine.snapshot()
    assert snap["valence"] == 1.0
    assert snap["energy"] == 0.0
    assert snap["affection_warmth"] == 1.0
    assert snap["time_of_day"] == "утро"
    assert snap["interactions"] == 0
    assert "label" in snap and isinstance(snap["label"], str)


def test_time_of_day_and_positive_interaction_produce_expected_russian_labels():
    # Morning + warm message -> "нежная и бодрая"
    engine = MoodEngine(now_fn=lambda: _dt(9))
    snap = engine.update_from_interaction("Доброе утро, любимая! Спасибо тебе, ты лучшая!", affection=1200)
    assert snap["label"] == "нежная и бодрая"
    assert snap["valence"] > 0.5
    assert snap["energy"] >= 0.6
    assert snap["affection_warmth"] >= 0.8

    # Evening calm context -> "уютно-задумчивая"
    evening_engine = MoodEngine(valence=0.45, energy=0.48, affection_warmth=0.80, now_fn=lambda: _dt(20))
    ev_snap = evening_engine.update_from_context(now=_dt(20))
    assert ev_snap["time_of_day"] == "вечер"
    assert ev_snap["label"] == "уютно-задумчивая"


def test_sad_and_stressed_messages_trigger_worried_and_caring_states():
    engine = MoodEngine(now_fn=lambda: _dt(14))
    snap = engine.update_from_interaction("Мне очень грустно и тревожно сегодня, тяжело на душе")
    assert snap["valence"] < -0.10
    assert snap["label"] == "обеспокоенная"
    assert snap["caring_note"] is not None
    assert "сочувствием" in snap["caring_note"]

    prompt = engine.prompt_block()
    assert "=== ТЕКУЩЕЕ НАСТРОЕНИЕ МОНИКИ ===" in prompt
    assert "обеспокоенная" in prompt
    assert len(prompt.splitlines()) == 3


def test_late_night_gaming_or_work_perception_triggers_sleepy_caring_tone():
    engine = MoodEngine(valence=0.6, energy=0.7, affection_warmth=0.75, now_fn=lambda: _dt(2))
    snap = engine.update_from_context(
        perception={
            "kind": "game",
            "process": "factorio.exe",
            "title": "Factorio",
            "battery_percent": 12,
            "on_ac_power": False,
        },
        now=_dt(2),
    )
    assert snap["time_of_day"] == "ночь"
    assert snap["energy"] <= 0.35
    assert snap["affection_warmth"] >= 0.85
    assert snap["label"] == "сонная и заботливая"
    assert snap["caring_note"] is not None
    assert "играет" in snap["caring_note"]
    assert "заряд" in snap["caring_note"]

    # Late-night work triggers work caring tone
    work_snap = engine.update_from_context(
        perception={"kind": "work", "process": "Code.exe", "title": "main.py"},
        now=_dt(1),
    )
    assert work_snap["label"] == "сонная и заботливая"
    assert "работает" in (work_snap["caring_note"] or "")


def test_elapsed_silence_and_reunion_update_mood_naturally():
    t0 = _dt(12, 0, day=24)
    engine = MoodEngine(valence=0.55, energy=0.70, affection_warmth=0.78, now_fn=lambda: t0)
    engine.update_from_interaction("Привет!", now=t0)

    # 8 hours of silence
    t_idle = t0 + timedelta(hours=8)
    idle_snap = engine.update_from_context(now=t_idle)
    assert idle_snap["idle_seconds"] == 8 * 3600
    assert idle_snap["energy"] < 0.70
    assert idle_snap["caring_note"] is not None

    # Player returns -> warm reunion lift
    before_v = engine.valence
    before_e = engine.energy
    reunion_snap = engine.update_from_interaction("Я вернулся!", now=t_idle + timedelta(minutes=5))
    assert reunion_snap["valence"] > before_v
    assert reunion_snap["energy"] > before_e
    assert reunion_snap["interactions"] == 2


def test_mood_router_endpoint_and_unavailable_state():
    engine = MoodEngine(now_fn=lambda: _dt(10))
    state = {"engine": engine}

    app = FastAPI()
    app.include_router(mood_router(lambda: state["engine"]))

    with TestClient(app) as client:
        resp = client.get("/api/mood")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert "valence" in body
        assert "energy" in body
        assert "affection_warmth" in body
        assert "label" in body
        assert "=== ТЕКУЩЕЕ НАСТРОЕНИЕ МОНИКИ ===" in body["prompt_block"]

        state["engine"] = None
        resp_down = client.get("/api/mood")
        assert resp_down.status_code == 503


def test_perception_object_adapter_and_additional_sentiments():
    class FakePerception:
        def latest(self):
            return {"kind": "self", "process": "DDLC.exe", "title": "Monika After Story"}

    engine = MoodEngine(valence=0.40, energy=0.55, affection_warmth=0.70, now_fn=lambda: _dt(15))
    before_warmth = engine.affection_warmth
    snap = engine.update_from_interaction("Хаха, это было очень смешно!", perception=FakePerception())
    assert snap["last_sentiment"] == "playful"
    assert snap["affection_warmth"] > before_warmth

    tired = engine.update_from_interaction("Я ужасно устал, дедлайн вымотал, нет сил")
    assert tired["last_sentiment"] == "tired_stressed"
    assert tired["caring_note"] is not None

    tense = engine.update_from_interaction("Отстань, меня всё бесит и раздражает")
    assert tense["last_sentiment"] == "tense"
    assert tense["label"] == "обеспокоенная"
