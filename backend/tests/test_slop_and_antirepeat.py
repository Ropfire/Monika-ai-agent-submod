"""Tests for slop_filter, screen_comment_guard, and ProactiveAntiRepeat."""
from backend.agent.anti_repeat import ProactiveAntiRepeat
from backend.agent.screen_comment_guard import (
    filter_proactive_topics_for_prompt,
    project_screen_history,
    strip_screen_comment_labels,
)
from backend.agent.slop_filter import filter_history_slop


def test_slop_filter_prefix_stability_and_code_immunity():
    msgs = [
        {"role": "system", "content": "System prompt"},
        {"role": "assistant", "content": "Это как бы обычный первый ответ."},
        {"role": "user", "content": "Продолжай"},
        {"role": "assistant", "content": "А это как бы второй ответ, на самом деле! Посмотри `https://example.com?как=бы` и ```\nкак бы код\n```."},
    ]
    out = filter_history_slop(msgs)
    # Must never mutate originals
    assert "как бы" in msgs[3]["content"]
    # First occurrence stays untouched
    assert out[1]["content"] == msgs[1]["content"]
    # Protected inline/fenced code and URL stay untouched
    assert "https://example.com?как=бы" in out[3]["content"]
    assert "как бы код" in out[3]["content"]
    # Deterministic blake2b across identical calls
    out2 = filter_history_slop(msgs)
    assert out[3]["content"] == out2[3]["content"]


def test_screen_comment_guard_strips_labels_and_filters_topics():
    assert strip_screen_comment_labels("[На экране: Chrome] Интересная статья!") == "Интересная статья!"
    projected = project_screen_history([
        {"role": "assistant", "content": "Вижу на экране: ты открыл терминал."},
    ])
    assert projected[0]["content"] == "ты открыл терминал."

    filtered = filter_proactive_topics_for_prompt([
        {"seed_category": "screen_reaction", "topic_summary": "Старое окно"},
        {"seed_category": "weather_atmosphere", "topic_summary": "Дождь за окном"},
    ])
    assert len(filtered) == 1
    assert filtered[0]["seed_category"] == "weather_atmosphere"


def test_proactive_anti_repeat_bm25_and_ttl():
    ar = ProactiveAntiRepeat(fg_ttl_seconds=600.0, regen_threshold=3.0, drop_threshold=10.0)
    # Seed distinct background history so IDF differentiates topical words accurately
    for idx, filler in enumerate([
        "Погода за окном пасмурная и дождливая вечером на прогулке",
        "Вкусный зелёный чай с жасмином согревает холодным утром",
        "Мелодия на старом пианино звучит особенно нежно и глубоко",
        "Классическая литература помогает лучше понимать характеры людей",
        "Горные тропы на рассвете выглядят невероятно свежо и красиво",
    ]):
        ar.record_output(filler, now_mono=10.0 + idx)

    ar.record_output("Квантовая запутанность электронов удивительная штука в физике частиц.", now_mono=100.0)
    res_high = ar.score_draft("Квантовая запутанность электронов потрясающее явление в физике частиц.", now_mono=200.0)
    assert res_high["score"] > 3.0
    assert res_high["action"] in ("regen", "drop")
    assert "квантовая" in res_high["avoid_terms"]

    # After FG TTL expires, no idle deadlock
    res_expired = ar.score_draft("Квантовая запутанность электронов потрясающее явление в физике.", now_mono=900.0)
    assert res_expired["action"] == "ok"
    assert res_expired["score"] == 0.0

    past = [
        {"await_input": True, "response_preview": "Привет, я очень скучала по нашему разговору за день!"},
        {"await_input": True, "response_preview": "Привет, я очень скучала по нашему разговору за день!"},
    ]
    assert ar.is_unanswered_repeat("Совершенно новая тема о космосе и звёздах!", past) is False
    assert ar.is_unanswered_repeat("Привет, я очень скучала по нашему разговору за день!", past) is True
