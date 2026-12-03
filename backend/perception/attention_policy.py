"""Attention policy: what the app is, how long to watch it, how to escalate.

No screenshots here — only decisions about sampling cadence and whether the
unknown-application chain (memory → web → ask player → remember) applies.
"""
import os
from typing import Any, Dict, Iterable, Optional

GAME_PROCESSES = {
    "eldenring.exe", "factorio.exe", "rimworldwin64.exe", "minecraft.exe",
    "javaw.exe", "dota2.exe", "cs2.exe", "gta5.exe", "cyberpunk2077.exe",
    "bg3.exe", "bg3_dx11.exe", "rimworldwin.exe", "terraria.exe",
    "genshinimpact.exe", "stardew valley.exe", "hollow_knight.exe",
    "hoi4.exe", "eu4.exe", "stellaris.exe", "ck3.exe", "vic3.exe",
    "civilizationvi.exe", "civ6.exe", "witcher3.exe", "hl2.exe",
    "portal2.exe", "valorant.exe", "helldivers2.exe", "skyrimse.exe",
    "fallout4.exe",
}

WORK_PROCESSES = {
    "code.exe", "devenv.exe", "pycharm64.exe", "idea64.exe", "sublime_text.exe",
    "notepad++.exe", "windowsterminal.exe", "powershell.exe", "pwsh.exe",
    "cmd.exe", "explorer.exe", "blender.exe", "photoshop.exe", "figma.exe",
}

BROWSER_PROCESSES = {
    "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "brave.exe",
    "yandex.exe", "vivaldi.exe",
}

SELF_PROCESSES = {"ddlc.exe", "python.exe", "pythonw.exe"}

# How long a session may stay "active" and how often we sample it.
POLICY = {
    "game": {"session_seconds": 4 * 60 * 60, "interval_seconds": 120},
    "work": {"session_seconds": 25 * 60, "interval_seconds": 60},
    "browser": {"session_seconds": 15 * 60, "interval_seconds": 60},
    "self": {"session_seconds": 0, "interval_seconds": 0},
    "unknown": {"session_seconds": 10 * 60, "interval_seconds": 45},
}


def _basename(path: Optional[str]) -> str:
    return os.path.basename(path or "").lower()


def classify(sample: Dict[str, Any]) -> str:
    """Return one of: game, work, browser, self, unknown."""
    window = (sample or {}).get("window") or {}
    exe = (window.get("exe") or "").lower()
    process = (window.get("process") or _basename(exe)).lower()
    if not process:
        return "unknown"
    if process in SELF_PROCESSES:
        return "self"
    if process in GAME_PROCESSES:
        return "game"
    if process in BROWSER_PROCESSES:
        return "browser"
    if process in WORK_PROCESSES:
        return "work"
    if any(marker in exe for marker in ("steamapps\\common", "epic games", "gog games", "\\games\\", "\\игры\\")):
        return "game"
    return "unknown"


def policy_for(kind: str) -> Dict[str, int]:
    return dict(POLICY.get(kind, POLICY["unknown"]))


def should_escalate(sample: Dict[str, Any], known_apps: Iterable[str] = ()) -> bool:
    """
    Unknown apps need the memory → web → ask → remember chain.

    Already remembered apps (``known_apps``) skip the chain: asking twice is
    annoying, and the whole point is to remember once and move on.
    """
    if classify(sample) != "unknown":
        return False
    window = (sample or {}).get("window") or {}
    process = (window.get("process") or _basename(window.get("exe"))).lower()
    known = {str(name).lower() for name in known_apps}
    return bool(process) and process not in known


def describe(sample: Dict[str, Any], kind: Optional[str] = None) -> str:
    """Short human-readable line Monica can use in her own words."""
    window = (sample or {}).get("window") or {}
    kind = kind or classify(sample)
    process = window.get("process") or "неизвестная программа"
    title = window.get("title") or ""
    if kind == "self":
        return "рядом со мной, в нашей собственной комнате"
    if kind == "game":
        return "в игре «%s»" % (title or process)
    if kind == "work":
        return "работает в «%s»" % (title or process)
    if kind == "browser":
        return "в браузере: %s" % (title or process)
    return "в программе «%s»" % (title or process)


def next_interval(kind: str) -> int:
    return policy_for(kind)["interval_seconds"]
