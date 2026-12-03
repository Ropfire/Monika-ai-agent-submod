"""Whitelisted in-game embodiment actions shared with the Ren'Py client."""
import re
from typing import Dict, List, Optional

# Values must match MAS catalogs; the client resolves and confirms them.
WEATHER = {"clear", "rain", "snow", "thunder", "overcast"}
WEATHER_ALIASES = {"sun": "clear", "sunny": "clear", "default": "clear"}
MINIGAMES = {"pong", "chess", "nou", "hangman"}
MUSIC = {"piano", "monika", "your_reality", "silence", "stop"}
MUSIC_ALIASES = {"calm": "piano"}
LOOKS = {"clothes", "hair"}
WARDROBE_PARAM_ACTIONS = {"clothes", "hair", "acs", "unwear_acs"}
REQUIRE_CONFIRMATION = {"islands", "minigame", "clothes", "hair"}
_SAFE_ITEM_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,79}$")


def parse_action(value: str) -> Optional[Dict[str, str]]:
    """Parse 'weather:rain', 'islands', 'minigame:chess', 'clothes:sweater_black' into a safe action."""
    if not value:
        return None
    parts = value.strip().lower().split(":", 1)
    name = parts[0]
    param = parts[1].strip() if len(parts) > 1 and parts[1].strip() else None

    if name == "islands":
        return {"type": "islands"}
    if name == "weather" and param is not None:
        resolved = WEATHER_ALIASES.get(param, param)
        if resolved in WEATHER:
            return {"type": "weather", "value": resolved}
    if name == "minigame" and param in MINIGAMES:
        return {"type": "minigame", "value": param}
    if name == "music" and param is not None:
        resolved = MUSIC_ALIASES.get(param, param)
        if resolved in MUSIC:
            return {"type": "music", "value": resolved}
    if name in WARDROBE_PARAM_ACTIONS and param is not None:
        if _SAFE_ITEM_ID_RE.match(param):
            return {"type": name, "value": param}
        return None
    if name in LOOKS and param is None:
        return {"type": name}
    if name in ("kiss", "hug", "holdme") and param is None:
        return {"type": "affection", "value": name}
    return None


def normalize_actions(raw_actions: List[str]) -> List[Dict[str, str]]:
    """Drop unknown values instead of forwarding them to the game."""
    normalized: List[Dict[str, str]] = []
    seen = set()
    for raw in raw_actions or []:
        action = parse_action(raw)
        if not action:
            continue
        key = (action["type"], action.get("value"))
        if key in seen:
            continue
        seen.add(key)
        normalized.append(action)
    return normalized
