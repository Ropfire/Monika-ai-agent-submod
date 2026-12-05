"""Lightweight optional Tkinter overlay for Monika PC Observer (ScreenObservationExposure + HUD)."""
from __future__ import annotations

import queue
import threading
from typing import Optional, Tuple


class OverlayManager:
    """Thread-safe tiny always-on-top indicator pill + ephemeral toast/subtitle overlay."""

    def __init__(self, enabled: bool = False) -> None:
        self.enabled = bool(enabled)
        self._cmd_q: "queue.Queue[Tuple[str, str]]" = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._status_text = "👁️ Моника"
        self._status_bg = "#2b193d"

    def start(self) -> None:
        if not self.enabled or (self._thread is not None and self._thread.is_alive()):
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_tk, name="MonikaOverlay", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._cmd_q.put(("quit", ""))

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)
        if self.enabled:
            self.start()
        else:
            self.stop()

    def set_exposure_state(self, *, active: bool, privacy: bool, capturing: bool = False) -> None:
        if privacy:
            self._status_text = "🔒 Privacy"
            self._status_bg = "#475569"
        elif capturing:
            self._status_text = "📸 Сканирую..."
            self._status_bg = "#be185d"
        elif active:
            self._status_text = "👁️ Моника видит"
            self._status_bg = "#3b1d54"
        else:
            self._status_text = "⏸️ VLM выкл"
            self._status_bg = "#334155"
        self._cmd_q.put(("badge", f"{self._status_bg}|{self._status_text}"))

    def show_toast(self, text: str) -> None:
        if self.enabled and text:
            self._cmd_q.put(("toast", str(text)[:140]))

    def _run_tk(self) -> None:  # pragma: no cover - GUI thread
        try:
            import tkinter as tk
        except Exception:
            return

        root = tk.Tk()
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.attributes("-alpha", 0.86)
        root.configure(bg=self._status_bg)

        sw = root.winfo_screenwidth()
        root.geometry(f"+{max(20, sw - 190)}+18")

        label = tk.Label(
            root,
            text=self._status_text,
            bg=self._status_bg,
            fg="#fdf2f8",
            font=("Segoe UI", 9, "bold"),
            padx=10,
            pady=4,
        )
        label.pack()

        toast_var = {"text": "", "ttl": 0}

        def _poll() -> None:
            if self._stop_event.is_set():
                root.destroy()
                return
            try:
                while True:
                    kind, val = self._cmd_q.get_nowait()
                    if kind == "quit":
                        root.destroy()
                        return
                    if kind == "badge" and "|" in val:
                        bg, txt = val.split("|", 1)
                        root.configure(bg=bg)
                        label.configure(bg=bg, text=txt)
                    elif kind == "toast":
                        toast_var["text"] = val
                        toast_var["ttl"] = 18
                        label.configure(text=f"💬 {val[:44]}")
            except queue.Empty:
                pass
            if toast_var["ttl"] > 0:
                toast_var["ttl"] -= 1
                if toast_var["ttl"] == 0:
                    root.configure(bg=self._status_bg)
                    label.configure(bg=self._status_bg, text=self._status_text)
            root.after(250, _poll)

        root.after(250, _poll)
        try:
            root.mainloop()
        except Exception:
            pass
