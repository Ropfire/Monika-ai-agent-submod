"""Windows PC collectors for Monika PC Observer (Win32, UIA, Steam, GPU, SMTC, OCR, RAM JPEG+dHash)."""
from __future__ import annotations

import asyncio
import io
import os
import re
import subprocess
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

try:
    import ctypes
    from ctypes import wintypes
except Exception:  # pragma: no cover
    ctypes = None  # type: ignore[assignment]
    wintypes = None  # type: ignore[assignment]

try:
    from PIL import Image
except ImportError:  # pragma: no cover - optional on headless server tests
    Image = None  # type: ignore[assignment]

try:
    import mss
except ImportError:  # pragma: no cover
    mss = None  # type: ignore[assignment]

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None  # type: ignore[assignment]

_GPU_CACHE: Tuple[float, Optional[Dict[str, Any]]] = (0.0, None)
_STEAM_ACF_NAME_RE = re.compile(r'"name"\s+"([^"]+)"', flags=re.IGNORECASE)
_SCHEME_URL_RE = re.compile(r"(?:https?://)?([a-zA-Z0-9.-]+\.[a-zA-Z]{2,}(?:/[^\s?#]*)?)")


def sanitize_url_for_telemetry(raw_url: str) -> Optional[str]:
    """Strip scheme, query string, credentials, and fragments from a browser URL/title."""
    text = (raw_url or "").strip()
    if not text:
        return None
    candidate = text if "://" in text else f"https://{text}"
    try:
        parsed = urlsplit(candidate)
    except Exception:
        return None
    host = (parsed.hostname or "").strip().lower()
    if not host or "." not in host:
        m = _SCHEME_URL_RE.search(text)
        if not m:
            return None
        return m.group(1)[:140]
    path = (parsed.path or "").rstrip("/")
    if path and path != "/":
        return f"{host}{path}"[:140]
    return host[:100]


def compute_dhash_64(image_or_bytes: Any) -> Optional[int]:
    """Compute a 64-bit difference hash (9x8 grayscale) for fast frame-diff gating."""
    if Image is None:
        return None
    try:
        if isinstance(image_or_bytes, (bytes, bytearray)):
            img = Image.open(io.BytesIO(bytes(image_or_bytes)))
        else:
            img = image_or_bytes
        gray = img.convert("L").resize((9, 8), Image.Resampling.BILINEAR)
        pixels = list(gray.getdata())
        bits = 0
        idx = 0
        for row in range(8):
            row_start = row * 9
            for col in range(8):
                if pixels[row_start + col] > pixels[row_start + col + 1]:
                    bits |= 1 << idx
                idx += 1
        return bits
    except Exception:
        return None


def dhash_hamming_distance(a: Optional[int], b: Optional[int]) -> int:
    if a is None or b is None:
        return 64
    return (int(a) ^ int(b)).bit_count()


def capture_screen_jpeg(
    *,
    target: str = "active_monitor",
    max_width: int = 1280,
    max_height: int = 720,
    quality: int = 80,
    fg_rect: Optional[Tuple[int, int, int, int]] = None,
    mas_rect: Optional[Tuple[int, int, int, int]] = None,
) -> Tuple[Optional[bytes], Optional[int], Dict[str, Any]]:
    """Capture target monitor strictly in RAM as fixed-point JPEG + dHash (no DDLC masking)."""
    if mss is None or Image is None:
        return None, None, {"error": "mss_or_pillow_missing"}

    try:
        with mss.mss() as sct:
            monitors = sct.monitors
            if len(monitors) <= 1:
                chosen_idx = 0
            elif target == "all":
                chosen_idx = 0
            elif target == "primary":
                chosen_idx = 1
            elif target.startswith("monitor_") and target[8:].isdigit():
                idx = int(target[8:])
                chosen_idx = idx if 1 <= idx < len(monitors) else 1
            elif target == "non_mas" and mas_rect is not None and len(monitors) > 2:
                mx = (mas_rect[0] + mas_rect[2]) // 2
                my = (mas_rect[1] + mas_rect[3]) // 2
                chosen_idx = 1
                for idx in range(1, len(monitors)):
                    m = monitors[idx]
                    inside = (m["left"] <= mx < m["left"] + m["width"]) and (m["top"] <= my < m["top"] + m["height"])
                    if not inside:
                        chosen_idx = idx
                        break
            else:
                # active_monitor
                chosen_idx = 1
                if fg_rect is not None:
                    fx = (fg_rect[0] + fg_rect[2]) // 2
                    fy = (fg_rect[1] + fg_rect[3]) // 2
                    for idx in range(1, len(monitors)):
                        m = monitors[idx]
                        if (m["left"] <= fx < m["left"] + m["width"]) and (m["top"] <= fy < m["top"] + m["height"]):
                            chosen_idx = idx
                            break

            mon = monitors[chosen_idx]
            shot = sct.grab(mon)
            img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            if img.width > max_width or img.height > max_height:
                img.thumbnail((max_width, max_height), Image.Resampling.LANCZOS)

            out = io.BytesIO()
            img.save(out, format="JPEG", quality=int(quality), optimize=True)
            jpeg_bytes = out.getvalue()
            dhash = compute_dhash_64(img)
            return jpeg_bytes, dhash, {
                "monitor_index": chosen_idx,
                "width": img.width,
                "height": img.height,
                "bytes": len(jpeg_bytes),
            }
    except Exception as exc:
        return None, None, {"error": str(exc)}


def _is_windows() -> bool:
    return os.name == "nt"


def get_process_name_by_pid(pid: int) -> str:
    if pid <= 0:
        return ""
    if psutil is not None:
        try:
            return psutil.Process(pid).name()
        except Exception:
            pass
    if _is_windows():
        try:
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            h = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if h:
                try:
                    buf = ctypes.create_unicode_buffer(512)
                    size = wintypes.DWORD(512)
                    if ctypes.windll.kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                        return os.path.basename(buf.value)
                finally:
                    ctypes.windll.kernel32.CloseHandle(h)
        except Exception:
            pass
    return ""


def get_foreground_window_info() -> Dict[str, Any]:
    if not _is_windows():
        return {"hwnd": 0, "pid": 0, "process": "", "title": "", "rect": None}
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return {"hwnd": 0, "pid": 0, "process": "", "title": "", "rect": None}
    length = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    rect = wintypes.RECT()
    rect_tuple = None
    if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        rect_tuple = (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
    return {
        "hwnd": int(hwnd),
        "pid": int(pid.value),
        "process": get_process_name_by_pid(int(pid.value)),
        "title": buf.value.strip(),
        "rect": rect_tuple,
    }


def get_visible_windows(limit: int = 8) -> List[Dict[str, Any]]:
    if not _is_windows():
        return []
    user32 = ctypes.windll.user32
    results: List[Dict[str, Any]] = []
    seen = set()

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(min(length + 1, 256))
        user32.GetWindowTextW(hwnd, buf, len(buf))
        title = buf.value.strip()
        if not title or title in ("Program Manager", "Windows Input Experience"):
            return True
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc = get_process_name_by_pid(int(pid.value))
        key = (proc.lower(), title[:80])
        if key in seen:
            return True
        seen.add(key)
        rect = wintypes.RECT()
        rect_tuple = None
        if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            rect_tuple = (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
        results.append({
            "process": proc or "unknown",
            "title": title[:160],
            "rect": rect_tuple,
        })
        return len(results) < limit

    try:
        user32.EnumWindows(WNDENUMPROC(_callback), 0)
    except Exception:
        pass
    return results


def get_idle_seconds() -> float:
    if not _is_windows():
        return 0.0

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

    lii = LASTINPUTINFO()
    lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
    if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
        tick = ctypes.windll.kernel32.GetTickCount()
        elapsed_ms = (tick - lii.dwTime) & 0xFFFFFFFF
        return round(elapsed_ms / 1000.0, 1)
    return 0.0


def get_os_presence_state() -> str:
    """Detect Windows desktop lock screen via OpenInputDesktop."""
    if not _is_windows():
        return "active"
    try:
        DESKTOP_SWITCHDESKTOP = 0x0100
        hdesk = ctypes.windll.user32.OpenInputDesktop(0, False, DESKTOP_SWITCHDESKTOP)
        if not hdesk:
            return "locked"
        ctypes.windll.user32.CloseDesktop(hdesk)
        return "active"
    except Exception:
        return "active"


def get_nvidia_gpu_stats(cache_ttl: float = 30.0) -> Optional[Dict[str, Any]]:
    global _GPU_CACHE
    now = time.monotonic()
    if now - _GPU_CACHE[0] < cache_ttl and _GPU_CACHE[1] is not None:
        return dict(_GPU_CACHE[1])
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,utilization.gpu,memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=2.5,
            creationflags=creationflags,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            _GPU_CACHE = (now, None)
            return None
        line = proc.stdout.strip().splitlines()[0]
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 4:
            return None
        stats = {
            "name": parts[0][:64],
            "util_percent": float(parts[1]),
            "mem_used_mb": int(float(parts[2])),
            "mem_total_mb": int(float(parts[3])),
        }
        _GPU_CACHE = (now, stats)
        return dict(stats)
    except Exception:
        _GPU_CACHE = (now, None)
        return None


def get_steam_running_game() -> Optional[Dict[str, Any]]:
    if not _is_windows():
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            app_id, _ = winreg.QueryValueEx(key, "RunningAppID")
            app_id_int = int(app_id or 0)
            if app_id_int <= 0:
                return None
            try:
                steam_path, _ = winreg.QueryValueEx(key, "SteamPath")
            except OSError:
                steam_path = ""
    except Exception:
        return None

    game_name = None
    candidate_dirs = []
    if steam_path:
        candidate_dirs.append(os.path.join(steam_path, "steamapps"))
        lib_vdf = os.path.join(steam_path, "steamapps", "libraryfolders.vdf")
        if os.path.isfile(lib_vdf):
            try:
                with open(lib_vdf, "r", encoding="utf-8", errors="ignore") as fh:
                    for match in re.findall(r'"path"\s+"([^"]+)"', fh.read()):
                        candidate_dirs.append(os.path.join(match.replace("\\\\", "\\"), "steamapps"))
            except Exception:
                pass

    for sdir in candidate_dirs:
        acf = os.path.join(sdir, f"appmanifest_{app_id_int}.acf")
        if os.path.isfile(acf):
            try:
                with open(acf, "r", encoding="utf-8", errors="ignore") as fh:
                    m = _STEAM_ACF_NAME_RE.search(fh.read())
                    if m:
                        game_name = m.group(1).strip()[:120]
                        break
            except Exception:
                pass

    return {"app_id": app_id_int, "game_name": game_name}


def parse_ide_context_from_title(process_name: str, title: str) -> Dict[str, Optional[str]]:
    proc = (process_name or "").lower()
    raw = (title or "").strip()
    if not raw:
        return {"ide_project": None, "ide_file": None}
    is_ide = any(k in proc for k in ("code", "cursor", "windsurf", "pycharm", "idea", "rider", "devenv", "antigravity"))
    if not is_ide:
        return {"ide_project": None, "ide_file": None}
    parts = [p.strip() for p in re.split(r"\s+[—-]\s+", raw) if p.strip()]
    if len(parts) >= 3:
        return {"ide_file": parts[0][:80], "ide_project": parts[1][:80]}
    if len(parts) == 2:
        return {"ide_file": None, "ide_project": parts[0][:80]}
    return {"ide_file": None, "ide_project": raw[:80]}


def get_uia_context(process_name: str, hwnd: int, title: str) -> Dict[str, Any]:
    """Collect safe browser domain or IDE project context via UIA + title heuristics."""
    ctx: Dict[str, Any] = {
        "browser_domain": None,
        "browser_tab": None,
        "ide_project": None,
        "ide_file": None,
        "active_panel_text": None,
    }
    proc = (process_name or "").lower()
    is_browser = any(b in proc for b in ("chrome", "msedge", "firefox", "opera", "brave", "vivaldi", "yandex"))
    if is_browser:
        if title:
            ctx["browser_tab"] = title[:120]
        try:
            import uiautomation as auto  # type: ignore

            ctrl = auto.ControlFromHandle(hwnd) if hwnd else None
            if ctrl is not None:
                edit = ctrl.EditControl(searchDepth=7)
                if edit and edit.Exists(0.05, 0.01):
                    val = edit.GetValuePattern().Value if hasattr(edit, "GetValuePattern") else ""
                    safe = sanitize_url_for_telemetry(val)
                    if safe:
                        ctx["browser_domain"] = safe
        except Exception:
            pass
    else:
        ide_ctx = parse_ide_context_from_title(process_name, title)
        ctx["ide_project"] = ide_ctx["ide_project"]
        ctx["ide_file"] = ide_ctx["ide_file"]
    return {k: v for k, v in ctx.items() if v}


async def _query_smtc_async() -> Optional[Dict[str, Any]]:
    try:
        from winsdk.windows.media.control import (  # type: ignore
            GlobalSystemMediaTransportControlsSessionManager as MediaManager,
            GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus,
        )

        mgr = await MediaManager.request_async()
        sess = mgr.get_current_session()
        if not sess:
            return None
        info = sess.get_playback_info()
        status_enum = info.playback_status if info else None
        is_playing = status_enum == PlaybackStatus.PLAYING
        status_str = "Playing" if is_playing else "Paused"
        props = await sess.try_get_media_properties_async()
        if not props:
            return None
        return {
            "title": (props.title or "").strip()[:120] or "",
            "artist": (props.artist or "").strip()[:80] or "",
            "audible": bool(is_playing),
        }
    except Exception:
        return None


def get_media_status_sync() -> Optional[Dict[str, Any]]:
    if not _is_windows():
        return None
    try:
        return asyncio.run(_query_smtc_async())
    except Exception:
        return None


def extract_ocr_text_from_jpeg(jpeg_bytes: bytes, max_chars: int = 260) -> Optional[str]:
    """Optional local Windows.Media.Ocr pass for dense text windows (never uploads raw image)."""
    if not _is_windows() or not jpeg_bytes:
        return None

    async def _run_win_ocr() -> Optional[str]:
        try:
            from winsdk.windows.media.ocr import OcrEngine  # type: ignore
            from winsdk.windows.graphics.imaging import BitmapDecoder  # type: ignore
            from winsdk.windows.storage.streams import InMemoryRandomAccessStream, DataWriter  # type: ignore

            engine = OcrEngine.try_create_from_user_profile_languages()
            if engine is None:
                return None
            stream = InMemoryRandomAccessStream()
            writer = DataWriter(stream)
            writer.write_bytes(jpeg_bytes)
            await writer.store_async()
            stream.seek(0)
            decoder = await BitmapDecoder.create_async(stream)
            bitmap = await decoder.get_software_bitmap_async()
            result = await engine.recognize_async(bitmap)
            text = re.sub(r"\s+", " ", (result.text or "")).strip()
            return text[:max_chars] if len(text) >= 12 else None
        except Exception:
            return None

    try:
        return asyncio.run(_run_win_ocr())
    except Exception:
        return None


def collect_full_telemetry(include_uia: bool = True) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Gather a complete telemetry sample matching backend `ClientSample` schema."""
    fg = get_foreground_window_info()
    vis = get_visible_windows(limit=8)
    idle_s = get_idle_seconds()
    presence = get_os_presence_state()
    gpu = get_nvidia_gpu_stats()
    steam = get_steam_running_game()
    media = get_media_status_sync()

    cpu_pct = None
    mem_pct = None
    batt_pct = None
    on_ac = None
    if psutil is not None:
        try:
            cpu_pct = float(psutil.cpu_percent(interval=None))
            mem_pct = float(psutil.virtual_memory().percent)
            batt = psutil.sensors_battery()
            if batt is not None:
                batt_pct = float(batt.percent)
                on_ac = bool(batt.power_plugged)
        except Exception:
            pass

    mas_rect = None
    clean_vis: List[Dict[str, str]] = []
    for item in vis:
        if (item.get("process") or "").lower() == "ddlc.exe" and item.get("rect"):
            mas_rect = item["rect"]
        clean_vis.append({"process": item.get("process", ""), "title": item.get("title", "")})

    uia = (
        get_uia_context(fg.get("process", ""), int(fg.get("hwnd", 0)), fg.get("title", ""))
        if include_uia and fg.get("hwnd")
        else {}
    )

    sample: Dict[str, Any] = {
        "window": {
            "process": fg.get("process") or None,
            "title": (fg.get("title") or "")[:180],
            "pid": fg.get("pid") or None,
        }
        if (fg.get("process") or fg.get("title"))
        else None,
        "visible_windows": clean_vis,
        "media": media,
        "system": {
            "cpu_percent": cpu_pct,
            "memory_used_percent": mem_pct,
            "battery_percent": batt_pct,
            "on_ac_power": on_ac,
        },
        "idle_seconds": idle_s,
        "gpu": gpu,
        "steam_app_id": steam["app_id"] if steam else None,
        "steam_game_name": steam.get("game_name") if steam else None,
        "uia": uia or None,
        "os_presence": presence,
    }
    meta = {
        "fg_rect": fg.get("rect"),
        "mas_rect": mas_rect,
        "fg_process": fg.get("process") or "",
    }
    return sample, meta
