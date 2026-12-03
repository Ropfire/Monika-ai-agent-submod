"""Tests for Plan 2: Wardrobe & Gift Lorebook (World Info), autonomous wardrobe validation, and gift reactions."""
from __future__ import annotations

import pytest

from backend.agent.lorebook import WardrobeLorebook
from backend.embodiment.actions import normalize_actions, parse_action


SAMPLE_WARDROBE = {
    "current": {
        "clothes": {"id": "blazer", "name": "Школьный блейзер"},
        "hair": {"id": "def", "name": "Хвост"},
        "acs": [
            {"id": "ribbon_white", "name": "Белая лента", "protected": False},
            {"id": "promisering", "name": "Кольцо обещания", "protected": True},
        ],
    },
    "unlocked": {
        "clothes": [
            {"id": "blazer", "name": "Школьный блейзер"},
            {"id": "sweater_black", "name": "Чёрный свитер"},
            {"id": "custom_kimono_mod", "name": "Кимоно сакуры"},
        ],
        "hair": [
            {"id": "def", "name": "Хвост"},
            {"id": "down", "name": "Распущенные волосы"},
        ],
        "acs": [
            {"id": "ribbon_white", "name": "Белая лента"},
            {"id": "glasses", "name": "Очки"},
            {"id": "promisering", "name": "Кольцо обещания"},
        ],
    },
}


def test_parse_and_normalize_parameterized_wardrobe_actions():
    assert parse_action("clothes:sweater_black") == {"type": "clothes", "value": "sweater_black"}
    assert parse_action("hair:down") == {"type": "hair", "value": "down"}
    assert parse_action("acs:glasses") == {"type": "acs", "value": "glasses"}
    assert parse_action("unwear_acs:ribbon_white") == {"type": "unwear_acs", "value": "ribbon_white"}
    # Unsafe ID with spaces/shell chars rejected
    assert parse_action("clothes:bad id;rm") is None
    # Bare clothes still works as selector
    assert parse_action("clothes") == {"type": "clothes"}

    norm = normalize_actions(["clothes:sweater_black", "hair:down", "weather:rain"])
    assert len(norm) == 3


def test_lorebook_world_info_context_and_custom_spritepack_fallback():
    lb = WardrobeLorebook()
    ctx = lb.format_wardrobe_context(
        wardrobe=SAMPLE_WARDROBE,
        user_message="На улице дождь, может наденешь уютный свитер?",
        weather="rain",
        time_of_day="вечер",
        cooldown_ready=True,
    )
    assert "ГАРДЕРОБ" in ctx
    assert "sweater_black" in ctx
    assert "Чёрный уютный свитер" in ctx
    # Custom spritepack not in JSON falls back gracefully to display_name
    assert "custom_kimono_mod" in ctx
    assert "Кимоно сакуры" in ctx


def test_lorebook_gift_context():
    lb = WardrobeLorebook()
    gift_ctx = lb.format_gift_context(
        {
            "gifts": [
                {
                    "id": "coffee",
                    "gift_name": "coffee",
                    "display_name": "Кофе",
                    "kind": "gift",
                    "times_given_before": 0,
                },
                {
                    "id": "ribbon_red",
                    "gift_name": "ribbon_red",
                    "display_name": "Алая лента",
                    "kind": "acs",
                    "sprite_id": "ribbon_red",
                    "times_given_before": 0,
                },
            ]
        }
    )
    assert "ПОДАРОК" in gift_ctx
    assert "Кофе" in gift_ctx
    assert "acs:ribbon_red" in gift_ctx


def test_validate_wardrobe_actions_blocks_locked_and_promisering_and_cooldown():
    lb = WardrobeLorebook()
    actions = [
        "clothes:sweater_black",
        "clothes:nonexistent_dress",
        "hair:down",
        "acs:glasses",
        "unwear_acs:promisering",
        "unwear_acs:ribbon_white",
        "weather:rain",
    ]
    filtered = lb.validate_wardrobe_actions(actions, SAMPLE_WARDROBE, allow_autonomous=True)
    assert "clothes:sweater_black" in filtered
    assert "hair:down" in filtered
    assert "acs:glasses" in filtered
    assert "unwear_acs:ribbon_white" in filtered
    assert "weather:rain" in filtered
    # Blocked: nonexistent and protected promise ring
    assert "clothes:nonexistent_dress" not in filtered
    assert "unwear_acs:promisering" not in filtered

    # When cooldown active (allow_autonomous=False), wardrobe changes dropped but weather kept
    cd_filtered = lb.validate_wardrobe_actions(actions, SAMPLE_WARDROBE, allow_autonomous=False)
    assert cd_filtered == ["weather:rain"]
