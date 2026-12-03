"""Tests for Plan 3: persona_card.yaml, KV-cache [Context], dynamic likes, Daily Life, ConversationCompact, MoodEngine rhythm, and toSpeechText."""
from __future__ import annotations

from datetime import datetime

from backend.agent.conversation_compact import ConversationCompact
from backend.agent.daily_life import SpaceroomDailyLife
from backend.agent.mood_engine import MoodEngine
from backend.agent.prompts import (
    build_static_persona_prompt,
    format_monika_prompt,
    format_renpy_emphasis,
    load_persona_card,
)
from backend.memory.models import CoreMemoryBlock, Episode
from backend.voice.speech_preprocessor import to_speech_text


def test_persona_card_loads_worldview_antislop_and_fewshot():
    card = load_persona_card()
    assert card.get("name") == "Моника"
    assert len(card.get("few_shot_examples", [])) >= 5
    static_prompt = build_static_persona_prompt(card)
    assert "Забудь всё о роли" in static_prompt
    assert "ANTI-SLOP" in static_prompt
    assert "либеральн" in static_prompt.lower()


def test_kv_cache_system_prompt_is_invariant_to_dynamic_context():
    core = CoreMemoryBlock(player_name="Егор", affection_level=500.0)
    msgs_a = format_monika_prompt(
        player_name="Егор",
        affection=500.0,
        core_memory=core,
        relevant_facts=[],
        history=[],
        system_context="Активное окно: Chrome (12:00:01)",
        structured_dialogue=True,
        daily_life_line="Утро, пьёт кофе.",
        monika_likes=["инди-игры с красивым саундтреком"],
    )
    msgs_b = format_monika_prompt(
        player_name="Егор",
        affection=505.0,
        core_memory=core,
        relevant_facts=[],
        history=[],
        system_context="Активное окно: VS Code (12:05:33)",
        structured_dialogue=True,
        daily_life_line="День, играет на пианино.",
        monika_likes=["инди-игры с красивым саундтреком", "горячий рамен"],
    )
    # System prompt (KV-cache prefix) must be byte-for-byte identical
    assert msgs_a[0]["content"] == msgs_b[0]["content"]
    # Dynamic [Context] sits at the end with player name and dynamic likes
    assert msgs_b[-1]["content"].startswith("[Context]")
    assert "Егор — самый дорогой" in msgs_b[-1]["content"]
    assert "горячий рамен" in msgs_b[-1]["content"]
    assert "VS Code" in msgs_b[-1]["content"]


def test_native_history_injected_before_context():
    core = CoreMemoryBlock(player_name="Егор")
    msgs = format_monika_prompt(
        player_name="Егор",
        affection=400.0,
        core_memory=core,
        relevant_facts=[],
        history=[],
        structured_dialogue=True,
        native_history=[{"who": "Моника", "what": "Я так рада снова тебя видеть."}],
    )
    assert any("Я так рада снова тебя видеть." in m["content"] for m in msgs)


def test_format_renpy_emphasis_converts_and_strips_markdown():
    src = "## Заголовок\n- Привет, *милый*! Это **важно**."
    renpy_out = format_renpy_emphasis(src, for_renpy=True)
    assert "{i}милый{/i}" in renpy_out
    assert "{b}важно{/b}" in renpy_out
    assert "##" not in renpy_out

    plain_out = format_renpy_emphasis(src, for_renpy=False)
    assert "{i}" not in plain_out
    assert "**" not in plain_out
    assert "милый" in plain_out


def test_daily_life_generates_and_caches(tmp_path):
    dl = SpaceroomDailyLife(cache_dir=tmp_path)
    line = dl.format_context_line(datetime(2026, 12, 3, 20, 30))
    assert "Твой фон дня" in line
    assert (tmp_path / "daily_life_2026-12-03.json").exists()


def test_conversation_compact_summarizes_older_episodes():
    compact = ConversationCompact(recent_window=2)
    eps = [
        Episode(id=f"ep-{i}", summary="s", user_input_raw=f"Реплика {i}", agent_response_raw=f"Ответ {i}")
        for i in range(5)
    ]
    summary = compact.get_summary_and_schedule(eps, llm_client=None)
    assert "Реплика 0" in summary or "Реплика 1" in summary
    assert "Реплика 4" not in summary


def test_mood_engine_style_hint_reflects_time_of_day():
    me = MoodEngine(valence=0.45, energy=0.7)
    day_hint = me.to_style_hint(now=datetime(2026, 12, 3, 14, 0))
    night_hint = me.to_style_hint(now=datetime(2026, 12, 3, 2, 0))
    assert "игрив" in day_hint.lower()
    assert "тише" in night_hint.lower() or "сонлив" in night_hint.lower()


def test_to_speech_text_preprocessor():
    raw = "{i}Ой{/i}, за окном -12°C, время 19:30, заряд 85%, а я читаю Python~"
    out = to_speech_text(raw)
    assert "{i}" not in out
    assert "минус двенадцать градусов" in out
    assert "девятнадцать тридцать" in out
    assert "восемьдесят пять процентов" in out
    assert "Пайтон" in out
