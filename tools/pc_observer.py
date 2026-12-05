"""Monika Windows PC Observer: low-overhead heartbeat, UIA/OCR/dHash gating, VLM upload & Tray UI."""
from __future__ import annotations

import argparse
import base64
from dataclasses import dataclass
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple
import webbrowser

# Ensure unbuffered UTF-8 output on Windows consoles & logs
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", line_buffering=True)

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import httpx

from tools.pc_collectors import (
    capture_screen_jpeg,
    collect_full_telemetry,
    dhash_hamming_distance,
    extract_ocr_text_from_jpeg,
)
from tools.pc_overlay import OverlayManager

try:
    import pystray
    from PIL import Image, ImageDraw
except ImportError:  # pragma: no cover - optional tray UI
    pystray = None  # type: ignore[assignment]
    Image = None  # type: ignore[assignment]
    ImageDraw = None  # type: ignore[assignment]


DEFAULT_BASE_URL = "http://192.168.0.40:23334"
DEFAULT_PAIRING_FILE = Path.home() / ".monika" / "monika-pairing.txt"
DEFAULT_PID_FILE = Path(tempfile.gettempdir()) / "monika_pc_observer.pid"
DEFAULT_STOP_FILE = Path(tempfile.gettempdir()) / "monika_pc_observer.stop"


@dataclass
class ObserverConfig:
    base_url: str = DEFAULT_BASE_URL
    telemetry_token: str = ""
    api_token: str = ""
    heartbeat_seconds: int = 8
    target: str = "active_monitor"
    dhash_threshold: int = 4
    idle_skip_seconds: float = 120.0
    max_auto_game_interval: int = 240
    max_auto_work_interval: int = 900
    overlay_enabled: bool = False
    tray_enabled: bool = True
    parent_pid: Optional[int] = None
    dry_run: bool = False


def load_pairing_settings(pairing_path: Optional[Path] = None) -> Dict[str, str]:
    """Read URL and tokens from `%USERPROFILE%/.monika/monika-pairing.txt` (supports raw token or KEY=VAL)."""
    path = pairing_path or Path(os.getenv("MONIKA_PAIRING_FILE") or DEFAULT_PAIRING_FILE)
    result: Dict[str, str] = {}
    if not path.is_file():
        return result
    try:
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            clean = line.strip()
            if not clean or clean.startswith("#"):
                continue
            if "=" in clean:
                key, val = clean.split("=", 1)
                result[key.strip()] = val.strip().strip('"').strip("'")
            elif "MONIKA_TELEMETRY_TOKEN" not in result:
                result["MONIKA_TELEMETRY_TOKEN"] = clean.strip('"').strip("'")
    except Exception:
        pass
    return result


def is_parent_alive(pid: Optional[int]) -> bool:
    if pid is None or pid <= 0:
        return True
    try:
        import psutil  # type: ignore

        return psutil.pid_exists(int(pid))
    except ImportError:
        pass
    if os.name == "nt":
        import ctypes

        SYNCHRONIZE = 0x00100000
        WAIT_TIMEOUT = 0x00000102
        h = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE, False, int(pid))
        if not h:
            return False
        try:
            res = ctypes.windll.kernel32.WaitForSingleObject(h, 0)
            return res == WAIT_TIMEOUT
        finally:
            ctypes.windll.kernel32.CloseHandle(h)
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def read_pid_file(pid_file: Path = DEFAULT_PID_FILE) -> Optional[int]:
    """Read observer PID from lockfile (supports plain integer or JSON)."""
    if not pid_file.is_file():
        return None
    try:
        raw = pid_file.read_text(encoding="utf-8", errors="ignore").strip()
        if not raw:
            return None
        if raw.startswith("{"):
            data = json.loads(raw)
            val = int(data.get("pid") or 0)
            return val if val > 0 else None
        val = int(raw.splitlines()[0].strip())
        return val if val > 0 else None
    except Exception:
        return None


def acquire_single_instance_lock(pid_file: Path = DEFAULT_PID_FILE, parent_pid: Optional[int] = None) -> bool:
    """Return True and atomically record current PID if no other live observer holds the lock."""
    existing_pid = read_pid_file(pid_file)
    own_pid = os.getpid()
    if existing_pid is not None and existing_pid != own_pid and is_parent_alive(existing_pid):
        return False
    try:
        pid_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {"pid": own_pid, "parent_pid": int(parent_pid) if parent_pid else None}
        tmp_file = pid_file.with_name(f"{pid_file.name}.{own_pid}.tmp")
        tmp_file.write_text(json.dumps(payload, ensure_ascii=True), encoding="utf-8")
        try:
            os.replace(tmp_file, pid_file)
        except OSError:
            if tmp_file.is_file():
                tmp_file.unlink()
            other_pid = read_pid_file(pid_file)
            if other_pid is not None and other_pid != own_pid and is_parent_alive(other_pid):
                return False
    except Exception:
        pass
    return True


def release_single_instance_lock(pid_file: Path = DEFAULT_PID_FILE) -> None:
    """Remove lockfile only if it belongs to the current process."""
    try:
        if read_pid_file(pid_file) == os.getpid() and pid_file.is_file():
            pid_file.unlink()
    except Exception:
        pass


def is_stop_requested(
    stop_file: Optional[Path] = DEFAULT_STOP_FILE,
    *,
    own_pid: Optional[int] = None,
    parent_pid: Optional[int] = None,
) -> bool:
    """Return True if an external shutdown marker targets this observer or its parent PID."""
    if stop_file is None or not stop_file.is_file():
        return False
    try:
        raw = stop_file.read_text(encoding="utf-8", errors="ignore").strip()
        if not raw or raw.lower() == "all":
            return True
        tokens = set(part.strip() for part in raw.replace(",", " ").split() if part.strip())
        if own_pid and str(own_pid) in tokens:
            return True
        if parent_pid and str(parent_pid) in tokens:
            return True
        return False
    except Exception:
        return False


def should_capture_vision(
    *,
    directive: Dict[str, Any],
    sample: Dict[str, Any],
    now_mono: float,
    last_capture_mono: float,
    local_privacy_mode: bool = False,
    idle_skip_seconds: float = 120.0,
) -> Tuple[bool, str]:
    """Decide whether this tick should capture a screenshot for OCR/VLM."""
    if local_privacy_mode or directive.get("privacy_mode"):
        return False, "privacy_mode"
    if not directive.get("enabled", False):
        return False, "vision_disabled"
    if (sample.get("os_presence") or "active") == "locked":
        return False, "os_locked"

    if directive.get("requested"):
        return True, "requested"

    idle_s = sample.get("idle_seconds")
    if isinstance(idle_s, (int, float)) and float(idle_s) >= idle_skip_seconds:
        return False, "idle"

    win = sample.get("window") or {}
    proc = str(win.get("process") or "").lower()
    if proc == "ddlc.exe":
        return False, "mas_focused_auto_skip"

    interval = int(directive.get("recommended_interval_seconds") or 900)
    if proc and any(g in proc for g in ("game", "steam")) or sample.get("steam_app_id"):
        interval = min(interval, 240)
    elif sample.get("gpu") and (sample["gpu"].get("util_percent") or 0) >= 60:
        interval = min(interval, 240)

    if last_capture_mono > 0 and (now_mono - last_capture_mono) < max(30, interval):
        return False, "cooldown"

    return True, "periodic"


class PCObserverAgent:
    """Adaptive telemetry + RAM-first VLM observer loop."""

    def __init__(
        self,
        cfg: ObserverConfig,
        *,
        http_client: Optional[httpx.Client] = None,
        overlay: Optional[OverlayManager] = None,
        collect_fn: Optional[Callable[[], Tuple[Dict[str, Any], Dict[str, Any]]]] = None,
        capture_fn: Optional[Callable[..., Tuple[Optional[bytes], Optional[int], Dict[str, Any]]]] = None,
        on_exit: Optional[Callable[[], None]] = None,
        stop_file: Optional[Path] = DEFAULT_STOP_FILE,
    ) -> None:
        self.cfg = cfg
        self.client = http_client or httpx.Client(trust_env=False, timeout=15.0)
        self._owns_client = http_client is None
        self.overlay = overlay or OverlayManager(enabled=cfg.overlay_enabled)
        self._collect_fn = collect_fn or collect_full_telemetry
        self._capture_fn = capture_fn or capture_screen_jpeg
        self._on_exit = on_exit
        self.stop_file = stop_file

        self.local_privacy_mode = False
        self.last_directive: Dict[str, Any] = {}
        self.last_capture_mono: float = 0.0
        self.last_sent_dhash: Optional[int] = None
        self.last_summary: str = ""
        self.tick_count: int = 0
        self.manual_trigger = threading.Event()
        self.stop_event = threading.Event()

    def _headers(self) -> Dict[str, str]:
        token = self.cfg.telemetry_token or self.cfg.api_token
        headers = {
            "Content-Type": "application/json",
            "X-Monika-Client": "pc_observer",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def toggle_privacy_remote(self, enabled: Optional[bool] = None) -> bool:
        target = (not self.local_privacy_mode) if enabled is None else bool(enabled)
        self.local_privacy_mode = target
        try:
            if not self.cfg.dry_run:
                resp = self.client.post(
                    f"{self.cfg.base_url.rstrip('/')}/api/perception/vision/toggle",
                    headers=self._headers(),
                    json={"privacy_mode": target},
                )
                if resp.status_code == 200:
                    data = resp.json()
                    self.local_privacy_mode = bool(data.get("privacy_mode", target))
        except Exception as exc:
            print(f"[Observer] Не удалось синхронизировать Privacy с сервером: {exc}", flush=True)
        self.overlay.set_exposure_state(
            active=bool(self.last_directive.get("enabled", True)) and not self.local_privacy_mode,
            privacy=self.local_privacy_mode,
        )
        return self.local_privacy_mode

    def run_tick(self, *, now_mono: Optional[float] = None) -> Dict[str, Any]:
        now = time.monotonic() if now_mono is None else float(now_mono)
        self.tick_count += 1

        sample, meta = self._collect_fn()
        sample["privacy_mode"] = self.local_privacy_mode

        manual_requested = self.manual_trigger.is_set()
        if manual_requested:
            self.manual_trigger.clear()

        directive: Dict[str, Any] = {
            "enabled": True,
            "privacy_mode": self.local_privacy_mode,
            "requested": manual_requested,
            "recommended_interval_seconds": self.cfg.max_auto_work_interval,
            "consent_epoch": self.last_directive.get("consent_epoch", 1),
        }

        if not self.cfg.dry_run:
            try:
                resp = self.client.post(
                    f"{self.cfg.base_url.rstrip('/')}/api/perception/client-heartbeat",
                    headers=self._headers(),
                    json=sample,
                )
                if resp.status_code == 200:
                    body = resp.json()
                    srv_dir = body.get("vision_directive")
                    if isinstance(srv_dir, dict):
                        directive = srv_dir
                        if srv_dir.get("privacy_mode") is not None:
                            self.local_privacy_mode = bool(srv_dir["privacy_mode"])
                        if manual_requested and not directive.get("requested"):
                            directive["requested"] = True
                else:
                    print(f"[Тик {self.tick_count}] Heartbeat отклонён сервером: HTTP {resp.status_code}", flush=True)
                    directive["enabled"] = False
            except Exception as exc:
                print(f"[Тик {self.tick_count}] Ошибка heartbeat: {exc}", flush=True)
                directive["enabled"] = False

        self.last_directive = directive
        self.overlay.set_exposure_state(
            active=bool(directive.get("enabled")),
            privacy=bool(self.local_privacy_mode or directive.get("privacy_mode")),
        )

        win = sample.get("window") or {}
        proc_label = f"{win.get('process') or 'desktop'}: {(win.get('title') or '')[:42]}"

        do_capture, reason = should_capture_vision(
            directive=directive,
            sample=sample,
            now_mono=now,
            last_capture_mono=self.last_capture_mono,
            local_privacy_mode=self.local_privacy_mode,
            idle_skip_seconds=self.cfg.idle_skip_seconds,
        )

        vision_sent = False
        skipped_reason = reason
        if do_capture:
            target = str(directive.get("target") or self.cfg.target or "active_monitor")
            jpeg_bytes, dhash, cap_meta = self._capture_fn(
                target=target,
                fg_rect=meta.get("fg_rect"),
                mas_rect=meta.get("mas_rect"),
            )
            if jpeg_bytes:
                is_requested = bool(directive.get("requested"))
                dist = dhash_hamming_distance(dhash, self.last_sent_dhash)
                if not is_requested and dist <= self.cfg.dhash_threshold and (now - self.last_capture_mono) < (self.cfg.max_auto_work_interval * 2):
                    skipped_reason = f"dhash_unchanged({dist})"
                else:
                    # Optional local OCR check on work/browser windows when periodic
                    uia = sample.get("uia") or {}
                    ocr_hint = ""
                    if not is_requested and not sample.get("steam_app_id") and not (uia.get("ide_project") or uia.get("browser_domain")):
                        ocr_text = extract_ocr_text_from_jpeg(jpeg_bytes)
                        if ocr_text:
                            ocr_hint = ocr_text[:120]

                    hint_parts = [p for p in [directive.get("reason"), proc_label, ocr_hint] if p]
                    hint = " | ".join(hint_parts)[:180]
                    if not self.cfg.dry_run:
                        self.overlay.set_exposure_state(active=True, privacy=False, capturing=True)
                        b64 = base64.b64encode(jpeg_bytes).decode("ascii")
                        v_payload = {
                            "image_base64": f"data:image/jpeg;base64,{b64}",
                            "hint": hint,
                            "request_id": directive.get("request_id"),
                            "consent_epoch": directive.get("consent_epoch"),
                        }
                        try:
                            v_resp = self.client.post(
                                f"{self.cfg.base_url.rstrip('/')}/api/perception/vision",
                                headers=self._headers(),
                                json=v_payload,
                                timeout=55.0,
                            )
                            if v_resp.status_code == 200:
                                v_data = v_resp.json()
                                self.last_summary = str(v_data.get("summary") or "")
                                self.last_capture_mono = now
                                self.last_sent_dhash = dhash
                                vision_sent = True
                                skipped_reason = f"sent({cap_meta.get('bytes', 0)//1024}KB)"
                                if self.last_summary:
                                    self.overlay.show_toast(self.last_summary)
                            else:
                                skipped_reason = f"http_{v_resp.status_code}"
                        except Exception as exc:
                            skipped_reason = f"vision_err:{exc}"
                        finally:
                            self.overlay.set_exposure_state(active=True, privacy=self.local_privacy_mode, capturing=False)
                    else:
                        self.last_capture_mono = now
                        self.last_sent_dhash = dhash
                        vision_sent = True
                        skipped_reason = f"dry_run({len(jpeg_bytes)//1024}KB)"
            else:
                skipped_reason = f"capture_failed({cap_meta.get('error', 'unknown')})"

        print(
            f"[Тик {self.tick_count}] {proc_label} | VLM: {skipped_reason}"
            + (f" | {self.last_summary[:70]}" if vision_sent and self.last_summary else ""),
            flush=True,
        )
        return {
            "tick": self.tick_count,
            "vision_sent": vision_sent,
            "reason": skipped_reason,
            "summary": self.last_summary,
        }

    def run_loop(self, *, once: bool = False) -> None:
        print("[ЭТАП 1/3: Инициализация Windows PC Observer]", flush=True)
        print(f"Сервер: {self.cfg.base_url} | Цель захвата: {self.cfg.target} | Heartbeat: {self.cfg.heartbeat_seconds}s", flush=True)
        if self.cfg.overlay_enabled:
            self.overlay.start()
        print("[ЭТАП 2/3: Запуск цикла телеметрии и адаптивного VLM]", flush=True)
        try:
            while not self.stop_event.is_set():
                if not is_parent_alive(self.cfg.parent_pid):
                    print("[Observer] Родительский процесс завершён (parent_guard). Выход.", flush=True)
                    break
                if is_stop_requested(self.stop_file, own_pid=os.getpid(), parent_pid=self.cfg.parent_pid):
                    print("[Observer] Получен сигнал остановки (stop_file). Выход.", flush=True)
                    break
                try:
                    self.run_tick()
                except Exception as exc:
                    print(f"[Тик {self.tick_count}] Неперехваченная ошибка тика: {exc}", flush=True)
                if once:
                    break
                # Wake early if manual trigger or stop event fires
                deadline = time.monotonic() + max(5, int(self.cfg.heartbeat_seconds))
                while time.monotonic() < deadline and not self.stop_event.is_set():
                    if (
                        self.manual_trigger.is_set()
                        or not is_parent_alive(self.cfg.parent_pid)
                        or is_stop_requested(self.stop_file, own_pid=os.getpid(), parent_pid=self.cfg.parent_pid)
                    ):
                        break
                    time.sleep(0.5)
        finally:
            print("[ЭТАП 3/3: Завершение работы PC Observer]", flush=True)
            self.stop_event.set()
            self.overlay.stop()
            if self._owns_client:
                self.client.close()
            if self._on_exit is not None:
                try:
                    self._on_exit()
                except Exception:
                    pass


def _create_tray_icon_image() -> Any:
    img = Image.new("RGBA", (64, 64), (43, 25, 61, 255))
    draw = ImageDraw.Draw(img)
    draw.ellipse((8, 8, 56, 56), fill=(190, 24, 93, 255), outline=(253, 242, 248, 255), width=3)
    draw.text((22, 20), "M", fill=(255, 255, 255, 255))
    return img


def _run_with_tray(agent: PCObserverAgent) -> None:  # pragma: no cover - GUI tray
    worker = threading.Thread(target=agent.run_loop, kwargs={"once": False}, daemon=True)

    def _on_toggle_privacy(icon, item) -> None:
        agent.toggle_privacy_remote()

    def _on_capture_now(icon, item) -> None:
        agent.manual_trigger.set()

    def _set_target(target_name: str):
        def _cb(icon, item) -> None:
            agent.cfg.target = target_name
            print(f"[Tray] Цель захвата изменена на: {target_name}", flush=True)
        return _cb

    def _on_toggle_overlay(icon, item) -> None:
        agent.overlay.set_enabled(not agent.overlay.enabled)

    def _on_open_dash(icon, item) -> None:
        webbrowser.open(f"{agent.cfg.base_url.rstrip('/')}/dashboard")

    def _on_quit(icon, item) -> None:
        agent.stop_event.set()
        if voice_listener is not None:
            voice_listener.stop_event.set()
        icon.stop()

    voice_listener = None
    voice_thread = None
    try:
        from tools.voice_listener import VoiceListener, VoiceListenerConfig

        def _is_mas_fg() -> bool:
            if sys.platform == "win32":
                try:
                    import ctypes
                    from ctypes import wintypes

                    user32 = ctypes.windll.user32
                    kernel32 = ctypes.windll.kernel32
                    user32.GetForegroundWindow.restype = wintypes.HWND
                    user32.IsWindowVisible.argtypes = [wintypes.HWND]
                    user32.IsWindowVisible.restype = wintypes.BOOL
                    user32.IsIconic.argtypes = [wintypes.HWND]
                    user32.IsIconic.restype = wintypes.BOOL
                    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
                    kernel32.OpenProcess.restype = wintypes.HANDLE
                    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

                    hwnd = user32.GetForegroundWindow()
                    if hwnd:
                        length = user32.GetWindowTextLengthW(hwnd)
                        buf = ctypes.create_unicode_buffer(max(1, length + 1))
                        user32.GetWindowTextW(hwnd, buf, len(buf))
                        live_title = (buf.value or "").lower()
                        if "monika after story" in live_title:
                            return True

                        pid = wintypes.DWORD(0)
                        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                        if pid.value:
                            if agent.cfg.parent_pid and int(pid.value) == int(agent.cfg.parent_pid):
                                return True
                            hproc = kernel32.OpenProcess(0x1000, False, pid.value)
                            if hproc:
                                try:
                                    pbuf = ctypes.create_unicode_buffer(512)
                                    psize = wintypes.DWORD(len(pbuf))
                                    if kernel32.QueryFullProcessImageNameW(hproc, 0, pbuf, ctypes.byref(psize)):
                                        proc_name = os.path.basename(pbuf.value).lower()
                                        if "ddlc" in proc_name:
                                            return True
                                finally:
                                    kernel32.CloseHandle(hproc)

                    # Если окно Monika After Story открыто и не свёрнуто — отправляем черновик в текстовое поле игры,
                    # даже если игрок в этот момент смотрел на другое окно или нажимал на трей.
                    found_open = [False]
                    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

                    def _enum_cb(whwnd, _lparam):
                        if not user32.IsWindowVisible(whwnd) or user32.IsIconic(whwnd):
                            return True
                        tlen = user32.GetWindowTextLengthW(whwnd)
                        if tlen > 0:
                            tbuf = ctypes.create_unicode_buffer(tlen + 1)
                            user32.GetWindowTextW(whwnd, tbuf, len(tbuf))
                            if "monika after story" in (tbuf.value or "").lower():
                                found_open[0] = True
                                return False
                        if agent.cfg.parent_pid:
                            wpid = wintypes.DWORD(0)
                            user32.GetWindowThreadProcessId(whwnd, ctypes.byref(wpid))
                            if int(wpid.value) == int(agent.cfg.parent_pid):
                                found_open[0] = True
                                return False
                        return True

                    user32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
                    return bool(found_open[0])
                except Exception:
                    pass
            win = getattr(agent, "last_window", None) or {}
            proc = str(win.get("process") or "").lower()
            title = str(win.get("title") or "").lower()
            return "ddlc" in proc or "monika after story" in title

        v_cfg = VoiceListenerConfig(
            base_url=agent.cfg.base_url,
            api_token=agent.cfg.api_token,
            mode=os.getenv("MONIKA_VOICE_LISTENER_MODE", "off") if os.getenv("MONIKA_VOICE_LISTENER_MODE") in ("off", "ptt", "hands_free") else "off",  # type: ignore[arg-type]
            follow_up_seconds=0.0,
            draft_to_mas_input=True,
        )
        voice_listener = VoiceListener(
            v_cfg,
            is_mas_foreground_fn=_is_mas_fg,
            on_status_fn=agent.overlay.show_toast,
        )
        voice_thread = threading.Thread(target=voice_listener.run_live_microphone_loop, daemon=True, name="monika-voice-listener")
        voice_thread.start()
    except Exception as exc:
        print(f"[VoiceListener] Инициализация пропущена: {exc}", flush=True)
        voice_listener = None

    def _set_voice_mode(new_mode: str):
        def _handler(icon, item) -> None:
            if voice_listener is not None:
                voice_listener.set_mode(new_mode)  # type: ignore[arg-type]
                print(f"[VoiceListener] Режим изменён из трея: {new_mode}", flush=True)
                if new_mode == "ptt":
                    agent.overlay.show_toast("🎙️ Микрофон: Push-to-Talk (F9)")
                elif new_mode == "hands_free":
                    agent.overlay.show_toast("🎙️ Микрофон: Hands-Free (Моника)")
                else:
                    agent.overlay.show_toast("🔇 Микрофон выключен")
                if new_mode != "off":
                    voice_listener.sync_wake_word(force=True)
        return _handler

    def _voice_mode_is(target_mode: str) -> bool:
        return voice_listener is not None and voice_listener.mode == target_mode

    menu = pystray.Menu(
        pystray.MenuItem(
            lambda _item: "🔒 Приватный режим: ВКЛ" if agent.local_privacy_mode else "👁️ Приватный режим: ВЫКЛ",
            _on_toggle_privacy,
            checked=lambda _item: agent.local_privacy_mode,
        ),
        pystray.MenuItem("📸 Показать экран Монике сейчас", _on_capture_now),
        pystray.MenuItem(
            "🖥️ Монитор захвата",
            pystray.Menu(
                pystray.MenuItem("Активный экран", _set_target("active_monitor"), checked=lambda _: agent.cfg.target == "active_monitor"),
                pystray.MenuItem("Экран без Моники", _set_target("non_mas"), checked=lambda _: agent.cfg.target == "non_mas"),
                pystray.MenuItem("Основной экран", _set_target("primary"), checked=lambda _: agent.cfg.target == "primary"),
                pystray.MenuItem("Все мониторы", _set_target("all"), checked=lambda _: agent.cfg.target == "all"),
            ),
        ),
        pystray.MenuItem(
            "🎙️ Голосовой ввод (Микрофон)",
            pystray.Menu(
                pystray.MenuItem("Выкл", _set_voice_mode("off"), checked=lambda _: _voice_mode_is("off")),
                pystray.MenuItem("Push-to-Talk (F9)", _set_voice_mode("ptt"), checked=lambda _: _voice_mode_is("ptt")),
                pystray.MenuItem("Hands-Free (Wake-Word)", _set_voice_mode("hands_free"), checked=lambda _: _voice_mode_is("hands_free")),
            ),
        ),
        pystray.MenuItem(
            "💬 Мини-индикатор на экране",
            _on_toggle_overlay,
            checked=lambda _item: agent.overlay.enabled,
        ),
        pystray.MenuItem("🌐 Открыть Web Dashboard", _on_open_dash),
        pystray.MenuItem("❌ Выход", _on_quit),
    )

    icon = pystray.Icon("monika_pc_observer", _create_tray_icon_image(), "Monika PC Observer", menu)

    def _stop_from_agent() -> None:
        agent.stop_event.set()
        if voice_listener is not None:
            voice_listener.stop_event.set()
        try:
            icon.stop()
        except Exception:
            pass

    agent._on_exit = _stop_from_agent

    def _parent_guard_loop() -> None:
        while not agent.stop_event.is_set():
            if not is_parent_alive(agent.cfg.parent_pid):
                print("[Observer] Родительский процесс завершён (watchdog). Выход.", flush=True)
                _stop_from_agent()
                break
            if is_stop_requested(agent.stop_file, own_pid=os.getpid(), parent_pid=agent.cfg.parent_pid):
                print("[Observer] Получен сигнал остановки (watchdog). Выход.", flush=True)
                _stop_from_agent()
                break
            agent.stop_event.wait(1.5)

    def _setup(tray_icon) -> None:
        tray_icon.visible = True
        if agent.stop_event.is_set():
            _stop_from_agent()
            return
        if agent.cfg.parent_pid or agent.stop_file is not None:
            threading.Thread(target=_parent_guard_loop, daemon=True, name="monika-parent-guard").start()
        if not worker.is_alive():
            worker.start()

    try:
        icon.run(setup=_setup)
    finally:
        agent.stop_event.set()
        if voice_listener is not None:
            voice_listener.stop_event.set()
        if worker.is_alive():
            worker.join(timeout=3.0)
        if voice_thread is not None and voice_thread.is_alive():
            voice_thread.join(timeout=2.0)


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Monika Windows PC Observer")
    p.add_argument("--url", default="", help="Base URL of Monika backend (default from pairing or 192.168.0.40:23334)")
    p.add_argument("--token", default="", help="MONIKA_TELEMETRY_TOKEN")
    p.add_argument("--heartbeat", type=int, default=8, help="Heartbeat interval in seconds (default 8)")
    p.add_argument("--target", default="active_monitor", help="active_monitor | non_mas | primary | all | monitor_N")
    p.add_argument("--parent-pid", type=int, default=0, help="Parent PID guard")
    p.add_argument("--once", action="store_true", help="Run a single heartbeat/capture tick and exit")
    p.add_argument("--no-tray", action="store_true", help="Run headless in console without system tray icon")
    p.add_argument("--overlay", action="store_true", help="Show ScreenObservationExposure corner indicator")
    p.add_argument("--dry-run", action="store_true", help="Collect & decide locally without HTTP calls")
    return p


def main(argv: Optional[list] = None) -> int:
    args = build_arg_parser().parse_args(argv)
    pairing = load_pairing_settings()
    base_url = (
        args.url
        or os.getenv("MONIKA_BASE_URL")
        or pairing.get("MONIKA_BASE_URL")
        or pairing.get("BACKEND_URL")
        or DEFAULT_BASE_URL
    )
    tel_token = (
        args.token
        or os.getenv("MONIKA_TELEMETRY_TOKEN")
        or pairing.get("MONIKA_TELEMETRY_TOKEN")
        or ""
    )
    api_token = os.getenv("MONIKA_API_TOKEN") or pairing.get("MONIKA_API_TOKEN") or ""

    cfg = ObserverConfig(
        base_url=base_url,
        telemetry_token=tel_token,
        api_token=api_token,
        heartbeat_seconds=max(5, int(args.heartbeat)),
        target=args.target,
        overlay_enabled=bool(args.overlay),
        tray_enabled=not bool(args.no_tray) and not bool(args.once),
        parent_pid=args.parent_pid if args.parent_pid > 0 else None,
        dry_run=bool(args.dry_run),
    )
    lock_acquired = False
    pid_file = DEFAULT_PID_FILE
    if not args.once and not args.dry_run:
        if not acquire_single_instance_lock(pid_file, parent_pid=cfg.parent_pid):
            print("[Observer] Уже запущен другой экземпляр PC Observer. Завершение дубликата.", flush=True)
            return 0
        lock_acquired = True
        if DEFAULT_STOP_FILE.is_file():
            try:
                DEFAULT_STOP_FILE.unlink()
            except Exception:
                pass

    agent = PCObserverAgent(cfg)
    try:
        if cfg.tray_enabled and pystray is not None and Image is not None:
            _run_with_tray(agent)
        else:
            agent.run_loop(once=bool(args.once))
    finally:
        if lock_acquired:
            release_single_instance_lock(pid_file)
            if is_stop_requested(DEFAULT_STOP_FILE, own_pid=os.getpid(), parent_pid=cfg.parent_pid):
                try:
                    DEFAULT_STOP_FILE.unlink()
                except Exception:
                    pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
