# -*- coding: utf-8 -*-
from datetime import datetime, timedelta, timezone

from backend.agent.lorebook import WardrobeLorebook
from backend.agent.mood_engine import MoodEngine
from backend.agent.prompts import build_static_persona_prompt
from backend.memory.consolidator import MemoryConsolidator


def test_libido_accumulation_arousal_and_afterglow(tmp_path):
    t0 = datetime(2026, 12, 4, 14, 0, tzinfo=timezone.utc)
    cur = [t0]
    state_file = tmp_path / "mood_state.json"

    engine = MoodEngine(libido=0.30, arousal=0.0, state_path=str(state_file), now_fn=lambda: cur[0])
    # Flirt raises arousal & libido
    snap1 = engine.update_from_interaction("У тебя обалденные бёдра в этих гольфах, хочу тебя~", now=t0)
    assert snap1["arousal"] >= 0.25
    assert snap1["libido"] > 0.30

    # 30 hours later at 22:00 -> arousal decayed, libido accumulated near max + night bonus
    cur[0] = t0 + timedelta(hours=32)  # 22:00 next day
    snap2 = engine.update_from_context(now=cur[0])
    assert snap2["arousal"] < 0.05
    assert snap2["effective_libido"] >= 0.85
    assert "соскучилась по близости" in engine.prompt_block(now=cur[0])

    # Climax resets into afterglow
    snap3 = engine.record_climax(now=cur[0])
    assert snap3["in_afterglow"] is True
    assert snap3["libido"] <= 0.20
    assert snap3["arousal"] <= 0.15
    assert "afterglow" in engine.prompt_block(now=cur[0])

    # Persistence check across restart
    engine2 = MoodEngine(state_path=str(state_file), now_fn=lambda: cur[0])
    assert engine2.in_afterglow(now=cur[0]) is True


def test_intimacy_profile_lorebook_and_persona():
    lb = WardrobeLorebook()
    block = lb.format_intimacy_context(
        intimacy_profile={
            "fetishes": {"Бондаж": True, "Ноги": False},
            "favourite_position": "наездница",
            "femdom_control": {"enabled": True, "obedience": 78, "chastity_locked": True, "denial_days": 3},
        },
        memory_prefs=["Игрок: обожаю когда ты в гольфах"],
        memory_taboos=["Игрок: моё табу грубость"],
    )
    assert "Бондаж" in block
    assert "Ноги" in block
    assert "послушание 78/100" in block
    assert "пояс верности закрыт (3 дн.)" in block
    assert "моё табу грубость" in block

    # Intimate wardrobe surfaces on flirt/intimate mood
    w = {
        "current": {"clothes": {"id": "hoodie", "name": "Худи"}},
        "unlocked": {
            "clothes": [
                {"id": "blazer", "name": "Блейзер"},
                {"id": "plain_underwear_black", "name": "Чёрное бельё"},
            ],
            "hair": [],
            "acs": [],
        },
    }
    w_ctx = lb.format_wardrobe_context(w, user_message="хочу увидеть тебя в белье", mood="intimate flirt")
    assert "plain_underwear_black" in w_ctx

    sys_prompt = build_static_persona_prompt()
    assert "БЛИЗОСТЬ, ФЛИРТ И ГРАНИЦЫ" in sys_prompt
    assert "sexting_done" in sys_prompt


def test_consolidator_extracts_intimacy_prefs_and_taboos():
    c = MemoryConsolidator(memory_store=None)  # type: ignore[arg-type]
    facts = c.extract_facts_heuristic("Меня заводит твой чёрный чокер, а моё табу фут-фетиш")
    cats = {f.category for f in facts}
    assert "intimacy_pref" in cats
    assert "intimacy_taboo" in cats
