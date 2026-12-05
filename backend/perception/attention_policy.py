"""Attention policy, Dwell-Time activity state machine, and anti-thrash guess gate.

Combines fast static classification with dwell thresholds, GPU fallback for unknown
indie games, orthogonal propensity/tone routing, and ActivityGuessGate backoff.
"""
from collections import deque
import os
import time
from typing import Any, Deque, Dict, Iterable, Optional, Tuple

GAME_PROCESSES = {
    "eldenring.exe", "factorio.exe", "rimworldwin64.exe", "minecraft.exe",
    "javaw.exe", "dota2.exe", "cs2.exe", "gta5.exe", "cyberpunk2077.exe",
    "bg3.exe", "bg3_dx11.exe", "rimworldwin.exe", "terraria.exe",
    "genshinimpact.exe", "stardew valley.exe", "hollow_knight.exe",
    "hoi4.exe", "eu4.exe", "stellaris.exe", "ck3.exe", "vic3.exe",
    "civilizationvi.exe", "civ6.exe", "witcher3.exe", "hl2.exe",
    "portal2.exe", "valorant.exe", "helldivers2.exe", "skyrimse.exe",
    "fallout4.exe", "warthunder.exe", "aces.exe",
}

WORK_PROCESSES = {
    "code.exe", "devenv.exe", "pycharm64.exe", "idea64.exe", "sublime_text.exe",
    "notepad++.exe", "windowsterminal.exe", "powershell.exe", "pwsh.exe",
    "cmd.exe", "explorer.exe", "blender.exe", "photoshop.exe", "figma.exe",
    "antigravity.exe", "cursor.exe", "obsidian.exe",
}

BROWSER_PROCESSES = {
    "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "brave.exe",
    "yandex.exe", "vivaldi.exe", "browser.exe",
}

VIDEO_PROCESSES = {
    "vlc.exe", "mpv.exe", "mpc-hc64.exe", "mpc-be64.exe", "potplayermini64.exe",
}

SELF_PROCESSES = {"ddlc.exe", "python.exe", "pythonw.exe"}

PRIVATE_PROCESS_HINTS = {
    "keepass.exe", "keepassxc.exe", "1password.exe", "bitwarden.exe",
}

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
    if not sample:
        return "unknown"
    if sample.get("steam_app_id"):
        return "game"
    window = sample.get("window") or {}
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

    # Unknown indie game heuristic: sustained high GPU load with active user input.
    gpu = sample.get("gpu") or {}
    gpu_util = gpu.get("util_percent")
    idle_s = sample.get("idle_seconds")
    if (
        isinstance(gpu_util, (int, float))
        and gpu_util >= 60.0
        and (idle_s is None or (isinstance(idle_s, (int, float)) and idle_s <= 60.0))
        and process not in WORK_PROCESSES
        and process not in BROWSER_PROCESSES
    ):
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
    """Short human-readable line Monika can use in her own words."""
    window = (sample or {}).get("window") or {}
    kind = kind or classify(sample)
    process = window.get("process") or "неизвестная программа"
    title = window.get("title") or ""
    steam_name = (sample or {}).get("steam_game_name") or ""
    if kind == "self":
        return "рядом со мной, в нашей собственной комнате"
    if kind == "game":
        return "в игре «%s»" % (steam_name or title or process)
    if kind == "work":
        return "работает в «%s»" % (title or process)
    if kind == "browser":
        return "в браузере: %s" % (title or process)
    return "в программе «%s»" % (title or process)


def next_interval(kind: str) -> int:
    return policy_for(kind)["interval_seconds"]


class DwellStateTracker:
    """
    Rule-based dwell-time activity state machine (from Project N.E.K.O.).

    Avoids erratic transitions on brief Alt-Tab spikes:
    - away (idle >= 15m and not watching audible media)
    - stale_returning (60s quiet window after wake/unlock/return)
    - focused_work (>= 90s in work app)
    - focused_video (>= 120s in video player or audible browser)
    - casual_browsing (>= 30s in browser)
    - gaming (game process / Steam / GPU >= 60%)
    - transitioning (>= 5 distinct windows within 5m)
    - private (explicit privacy_mode or password manager)
    """

    def __init__(self, *, return_quiet_seconds: float = 60.0) -> None:
        self.return_quiet_seconds = float(return_quiet_seconds)
        self._current_sig: str = ""
        self._sig_since: float = 0.0
        self._recent_switches: Deque[Tuple[float, str]] = deque(maxlen=32)
        self._was_unavailable: bool = False
        self._return_until: float = 0.0
        self._last_state: Dict[str, str] = {"state": "idle", "propensity": "open", "tone": "playful"}

    def snapshot(self) -> Dict[str, str]:
        return dict(self._last_state)

    def _ret(self, state: str, propensity: str, tone: str) -> Dict[str, str]:
        res = {"state": state, "propensity": propensity, "tone": tone}
        self._last_state = res
        return dict(res)

    def update(self, sample: Dict[str, Any], kind: str, now_mono: Optional[float] = None) -> Dict[str, str]:
        now = time.monotonic() if now_mono is None else float(now_mono)
        window = (sample or {}).get("window") or {}
        process = (window.get("process") or "").lower()
        title = (window.get("title") or "").lower()
        media = (sample or {}).get("media") or {}
        audible = bool(media.get("audible")) or bool(media.get("title"))
        idle_s = sample.get("idle_seconds")
        os_presence = (sample.get("os_presence") or "active").lower()

        if sample.get("privacy_mode") or process in PRIVATE_PROCESS_HINTS:
            return self._ret("private", "closed", "silent")

        if os_presence in ("locked", "suspended", "display_off"):
            self._was_unavailable = True
            return self._ret("away", "closed", "silent")

        if self._was_unavailable:
            self._was_unavailable = False
            self._return_until = now + self.return_quiet_seconds

        if now < self._return_until:
            return self._ret("stale_returning", "restricted_screen_only", "warm")

        if isinstance(idle_s, (int, float)) and idle_s >= 900.0 and not audible:
            return self._ret("away", "closed", "silent")

        sig = f"{kind}:{process}"
        if sig != self._current_sig:
            self._current_sig = sig
            self._sig_since = now
            self._recent_switches.append((now, sig))

        dwell = max(0.0, now - self._sig_since)
        cutoff = now - 300.0
        distinct_recent = {s for ts, s in self._recent_switches if ts >= cutoff}

        if kind == "self":
            return self._ret("self", "open", "warm")

        if kind == "game":
            return self._ret("gaming", "restricted_screen_only", "terse")

        if process in VIDEO_PROCESSES or (
            kind == "browser" and audible and any(k in title for k in ("youtube", "twitch", "netflix", "кино", "фильм"))
        ):
            if dwell >= 120.0:
                return self._ret("focused_video", "restricted_screen_only", "mellow")
            return self._ret("casual_browsing", "open", "witty")

        if len(distinct_recent) >= 5:
            return self._ret("transitioning", "restricted_screen_only", "concise")

        if kind == "work":
            if dwell >= 90.0:
                return self._ret("focused_work", "restricted_screen_only", "concise")
            return self._ret("work_warming", "open", "concise")

        if kind == "browser":
            if dwell >= 30.0:
                return self._ret("casual_browsing", "open", "witty")
            return self._ret("browsing_warming", "open", "witty")

        return self._ret("idle", "open", "playful")


class ActivityGuessGate:
    """
    Adaptive exponential backoff per (state, category) so Alt-Tab thrashing
    does not burn VLM/LLM calls. Resets immediately on unseen signature or user turn.
    """

    def __init__(self, *, base_seconds: float = 120.0, mult: float = 2.0, cap_seconds: float = 1800.0) -> None:
        self.base_seconds = float(base_seconds)
        self.mult = float(mult)
        self.cap_seconds = float(cap_seconds)
        self._streaks: Dict[Tuple[str, str], Tuple[int, float]] = {}
        self._last_global_at: float = 0.0

    def reset_on_user_turn(self) -> None:
        self._streaks.clear()

    def allow(self, state: str, category: str, now_mono: Optional[float] = None) -> bool:
        now = time.monotonic() if now_mono is None else float(now_mono)
        if self._last_global_at and (now - self._last_global_at) < min(30.0, self.base_seconds * 0.25):
            return False
        key = (state, category)
        entry = self._streaks.get(key)
        if entry is None:
            return True
        streak, last_ts = entry
        wait = min(self.cap_seconds, self.base_seconds * (self.mult ** max(0, streak - 1)))
        return (now - last_ts) >= wait

    def record(self, state: str, category: str, now_mono: Optional[float] = None) -> None:
        now = time.monotonic() if now_mono is None else float(now_mono)
        key = (state, category)
        prev_streak = self._streaks.get(key, (0, 0.0))[0]
        self._streaks[key] = (min(10, prev_streak + 1), now)
        self._last_global_at = now
