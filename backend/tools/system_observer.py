"""System telemetry (read-only) for Monica's situational awareness."""
import os
import shutil
import sys
import time
from datetime import datetime
from typing import Any, Dict, Optional

try:  # optional dependency
    import psutil
    if not hasattr(psutil, "cpu_percent"):
        psutil = None
except Exception:  # pragma: no cover
    psutil = None


def get_system_info(perception_snapshot: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    now = datetime.now()
    info: Dict[str, Any] = {
        "local_time": now.isoformat(timespec="seconds"),
        "utc_offset_minutes": int(now.astimezone().utcoffset().total_seconds() // 60),
        "platform": sys.platform,
        "python": sys.version.split()[0],
        "cwd": os.getcwd(),
    }

    if perception_snapshot and isinstance(perception_snapshot, dict):
        has_battery = (
            perception_snapshot.get("battery_percent") is not None
            or perception_snapshot.get("on_ac_power") is not None
        )
        player_pc: Dict[str, Any] = {
            "source": "gaming_pc_telemetry",
            "activity_kind": perception_snapshot.get("kind"),
            "active_process": perception_snapshot.get("process"),
            "active_window_title": perception_snapshot.get("title"),
            "cpu_percent": perception_snapshot.get("cpu_percent"),
            "memory_used_percent": perception_snapshot.get("memory_percent"),
            "has_battery": has_battery,
            "battery_percent": perception_snapshot.get("battery_percent"),
            "on_ac_power": perception_snapshot.get("on_ac_power"),
            "media_title": perception_snapshot.get("media_title"),
            "media_artist": perception_snapshot.get("media_artist"),
            "sampled_at": perception_snapshot.get("timestamp"),
        }
        info["player_pc"] = {k: v for k, v in player_pc.items() if v is not None}

    try:
        usage = shutil.disk_usage(os.path.abspath(os.sep))
        info["disk_free_gb"] = round(usage.free / 1024 ** 3, 1)
        info["disk_total_gb"] = round(usage.total / 1024 ** 3, 1)
    except OSError:
        pass

    if psutil is not None:
        try:
            server_cpu = psutil.cpu_percent(interval=0.1)
            memory = psutil.virtual_memory()
            boot = psutil.boot_time()
            uptime_h = round((time.time() - boot) / 3600.0, 1)
            if sys.platform.startswith("linux") or perception_snapshot:
                # Server host (e.g. Linux laptop at 192.168.0.40) — keep strictly separate
                # from player's desktop PC and never expose server laptop battery as player PC battery.
                info["backend_server"] = {
                    "note": "Домашний сервер бэкенда Моники (НЕ игровой ПК игрока)",
                    "cpu_percent": server_cpu,
                    "memory_used_percent": memory.percent,
                    "uptime_hours": uptime_h,
                }
            else:
                info["cpu_percent"] = server_cpu
                info["memory_used_percent"] = memory.percent
                info["uptime_hours"] = uptime_h
        except Exception:
            pass

    return info
