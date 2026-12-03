"""Active window, process and media telemetry (no screenshots)."""
import ctypes
import sys
from ctypes import wintypes
from typing import Any, Dict, Optional

try:
    import psutil
    if not hasattr(psutil, "Process"):
        psutil = None
except Exception:  # pragma: no cover
    psutil = None

MAX_TITLE = 512


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def _windows_available() -> bool:
    return sys.platform.startswith("win")


def get_active_window() -> Optional[Dict[str, Any]]:
    """Title, process name, pid and exe of the foreground window."""
    if not _windows_available():
        return None
    user32 = ctypes.windll.user32
    handle = user32.GetForegroundWindow()
    if not handle:
        return None

    length = user32.GetWindowTextLengthW(handle)
    # WinAPI GetWindowTextLengthW возвращает длину без \0; выделяем length + 1
    buffer = ctypes.create_unicode_buffer(min(max(length + 1, 2), MAX_TITLE))
    user32.GetWindowTextW(handle, buffer, len(buffer))
    title = buffer.value.strip()

    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))

    process_name = None
    exe = None
    if psutil is not None and pid.value:
        try:
            process = psutil.Process(pid.value)
            process_name = process.name()
            try:
                exe = process.exe()
            except (getattr(psutil, "AccessDenied", OSError), OSError):
                exe = None
        except (getattr(psutil, "NoSuchProcess", OSError), getattr(psutil, "AccessDenied", OSError), OSError, Exception):
            process = None

    return {
        "title": title,
        "pid": int(pid.value) or None,
        "process": process_name,
        "exe": exe,
    }


def get_media_info() -> Optional[Dict[str, Any]]:
    """
    Now playing, if a WinRT bridge is installed.

    SMTC requires WinRT bindings (``winsdk``/``winrt``), which are optional.
    Without them this honestly returns None instead of guessing.
    """
    if not _windows_available():
        return None
    try:
        from winsdk.windows.media.control import (  # type: ignore
            GlobalSystemMediaTransportControlsSessionManager as Manager,
        )
    except Exception:
        return None

    import asyncio

    async def read():
        manager = await Manager.request_async()
        session = manager.get_current_session()
        if session is None:
            return None
        props = await session.try_get_media_properties_async()
        return {
            "title": props.title or "",
            "artist": props.artist or "",
            "app": session.source_app_user_model_id or "",
        }

    try:
        return asyncio.run(read())
    except Exception:
        return None


def sample() -> Dict[str, Any]:
    """One telemetry snapshot: window + media, plus a reason when unavailable."""
    window = get_active_window()
    media = get_media_info()
    snapshot: Dict[str, Any] = {
        "window": window,
        "media": media,
        "platform": sys.platform,
    }
    if window is None:
        snapshot["reason"] = "active window unavailable"
    return snapshot
