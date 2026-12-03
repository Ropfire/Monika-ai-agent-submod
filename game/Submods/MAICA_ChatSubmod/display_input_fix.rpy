# -*- coding: utf-8 -*-
# Monika AI Agent - Windows Renderer (ANGLE/DirectX), Lockfile & Input/Backspace Reliability Fix
# Compatible with Ren'Py 6.99.12.4 (Python 2.7.10)

python early:
    # 0. Bypass stale/zombie *-DDLC-.lock in system %TEMP% (e.g. inherited by orphaned WMIC.exe)
    #    before game/0utils.rpy runs singleton.SingleInstance() at init -1500.
    def _mas_ai_prepare_clean_lockdir():
        import os
        import sys
        import tempfile
        if not sys.platform.startswith("win"):
            return
        try:
            sys_tmp = tempfile.gettempdir()
            base_dir = getattr(config, "basedir", None) or os.getcwd()
            # Check if system %TEMP% has an unremovable *-DDLC-.lock file
            blocked = False
            for fname in os.listdir(sys_tmp):
                if fname.endswith("-DDLC-.lock"):
                    fpath = os.path.join(sys_tmp, fname)
                    try:
                        os.unlink(fpath)
                    except OSError:
                        blocked = True
                        break
            if blocked:
                alt_tmp = os.path.join(base_dir, "_tmp")
                if not os.path.isdir(alt_tmp):
                    os.makedirs(alt_tmp)
                tempfile.tempdir = alt_tmp
        except Exception:
            pass

    _mas_ai_prepare_clean_lockdir()


init -1499 python:
    # Mark MAS singleton lockfile handle non-inheritable so child processes spawned by
    # submods (cmd.exe / wmic.exe) can NEVER inherit and hold the lockfile open.
    def _mas_ai_uninherit_singleton_lock():
        import sys
        if not sys.platform.startswith("win"):
            return
        try:
            import ctypes
            import msvcrt
            inst = globals().get("me")
            fd = getattr(inst, "fd", None)
            if fd is not None:
                handle = msvcrt.get_osfhandle(fd)
                # HANDLE_FLAG_INHERIT = 0x00000001 -> set to 0
                ctypes.windll.kernel32.SetHandleInformation(handle, 1, 0)
        except Exception:
            pass

    _mas_ai_uninherit_singleton_lock()


init -999 python:
    # 1. Switch default Windows renderer from legacy OpenGL ("gl") to DirectX ("angle")
    #    once to eliminate DWM flickering, tearing, and restore/resize artifacts on
    #    Windows 10/11 + NVIDIA high-refresh monitors. Respects any later manual Shift+G choice.
    #    NOTE: Never use `import renpy.*` inside default store — it shadows store.renpy (renpy.exports)!
    def _mas_ai_apply_angle_renderer():
        if not getattr(renpy, "windows", False):
            return
        try:
            if not getattr(persistent, "_mas_ai_angle_renderer_v1", False):
                __import__("renpy.angle.gldraw")
                cur_renderer = getattr(renpy.game.preferences, "renderer", "auto")
                if cur_renderer in ("auto", "gl", None):
                    renpy.game.preferences.renderer = "angle"
                persistent._mas_ai_angle_renderer_v1 = True
        except Exception:
            pass

    _mas_ai_apply_angle_renderer()

    # 2. Ensure responsive key repeat for Backspace / Delete / arrows.
    try:
        config.key_repeat = (0.3, 0.035)
    except Exception:
        pass


init -10 python:
    import time as _mas_ai_fix_time
    import pygame_sdl2 as _mas_ai_pg

    _mas_ai_user32 = None
    if getattr(renpy, "windows", False):
        try:
            import ctypes as _mas_ai_ctypes
            _mas_ai_user32 = _mas_ai_ctypes.windll.user32
        except Exception:
            _mas_ai_user32 = None

    _MAS_AI_VK_CONTROL = 0x11
    _MAS_AI_VK_MENU = 0x12
    _MAS_AI_VK_LWIN = 0x5B
    _MAS_AI_VK_RWIN = 0x5C

    def _mas_ai_win_key_down(vk_code):
        if _mas_ai_user32 is None:
            return None
        try:
            return bool(_mas_ai_user32.GetAsyncKeyState(vk_code) & 0x8000)
        except Exception:
            return None

    def _mas_ai_sanitize_mods(raw_mod):
        """
        Detects SDL2 stuck KMOD_ALT / KMOD_META / KMOD_CTRL bits (commonly left behind
        on Windows when Alt+Shift, Win+Space, or Alt+Tab is intercepted by the OS).
        Returns (clean_mod, had_stuck_mod).
        """
        clean_mod = int(raw_mod or 0)
        had_stuck = False

        if _mas_ai_user32 is None:
            return clean_mod, False

        if clean_mod & _mas_ai_pg.KMOD_ALT:
            if _mas_ai_win_key_down(_MAS_AI_VK_MENU) is False:
                clean_mod &= ~_mas_ai_pg.KMOD_ALT
                had_stuck = True

        if clean_mod & _mas_ai_pg.KMOD_META:
            lwin = _mas_ai_win_key_down(_MAS_AI_VK_LWIN)
            rwin = _mas_ai_win_key_down(_MAS_AI_VK_RWIN)
            if lwin is False and rwin is False:
                clean_mod &= ~_mas_ai_pg.KMOD_META
                had_stuck = True

        if clean_mod & _mas_ai_pg.KMOD_CTRL:
            if _mas_ai_win_key_down(_MAS_AI_VK_CONTROL) is False:
                clean_mod &= ~_mas_ai_pg.KMOD_CTRL
                had_stuck = True

        if had_stuck:
            try:
                _mas_ai_pg.key.set_mods(clean_mod)
            except Exception:
                pass

        return clean_mod, had_stuck

    _mas_ai_last_mod_check = [0.0]

    def _mas_ai_periodic_mod_guard():
        """
        Zero-cost periodic guard: only queries WinAPI when SDL2 reports Alt/Meta held,
        preventing stuck modifiers after Alt+Shift / Win+Space / Alt+Tab across the whole UI.
        """
        if _mas_ai_user32 is None:
            return
        try:
            mods = _mas_ai_pg.key.get_mods()
            if not (mods & (_mas_ai_pg.KMOD_ALT | _mas_ai_pg.KMOD_META)):
                return
            now = _mas_ai_fix_time.time()
            if now - _mas_ai_last_mod_check[0] < 0.25:
                return
            _mas_ai_last_mod_check[0] = now
            _mas_ai_sanitize_mods(mods)
        except Exception:
            pass

    if _mas_ai_periodic_mod_guard not in config.periodic_callbacks:
        config.periodic_callbacks.append(_mas_ai_periodic_mod_guard)

    # 3. Patch renpy.display.behavior.Input.event idempotently so Backspace (single + hold
    #    + Ctrl+Backspace) and editing/navigation keys never break after layout switches.
    _mas_ai_input_cls = renpy.display.behavior.Input
    if not getattr(_mas_ai_input_cls, "_mas_ai_input_fix_installed", False):
        _mas_ai_orig_input_event = _mas_ai_input_cls.event

        _MAS_AI_NAV_KEYS = (
            _mas_ai_pg.K_BACKSPACE,
            _mas_ai_pg.K_DELETE,
            _mas_ai_pg.K_LEFT,
            _mas_ai_pg.K_RIGHT,
            _mas_ai_pg.K_HOME,
            _mas_ai_pg.K_END,
            _mas_ai_pg.K_RETURN,
            _mas_ai_pg.K_KP_ENTER,
        )

        def _mas_ai_patched_input_event(self, ev, x, y, st):
            if self.editable and ev.type == _mas_ai_pg.KEYDOWN and getattr(ev, "key", None) in _MAS_AI_NAV_KEYS:
                self.old_caret_pos = self.caret_pos
                clean_mod, had_stuck = _mas_ai_sanitize_mods(getattr(ev, "mod", 0))
                ctrl_down = bool(clean_mod & _mas_ai_pg.KMOD_CTRL)
                alt_down = bool(clean_mod & _mas_ai_pg.KMOD_ALT)
                meta_down = bool(clean_mod & _mas_ai_pg.KMOD_META)
                key = ev.key
                l = len(self.content)

                # Always handle Backspace directly (single press, hold repeat, and Ctrl+Backspace).
                if key == _mas_ai_pg.K_BACKSPACE and not alt_down and not meta_down:
                    if self.content and self.caret_pos > 0:
                        if ctrl_down:
                            pos = self.caret_pos
                            while pos > 0 and self.content[pos - 1].isspace():
                                pos -= 1
                            while pos > 0 and not self.content[pos - 1].isspace():
                                pos -= 1
                            new_content = self.content[0:pos] + self.content[self.caret_pos:l]
                            self.caret_pos = pos
                        else:
                            new_content = self.content[0:self.caret_pos - 1] + self.content[self.caret_pos:l]
                            self.caret_pos -= 1
                        self.update_text(new_content, self.editable)

                    renpy.display.render.redraw(self, 0)
                    raise renpy.display.core.IgnoreEvent()

                # If SDL2 had a stuck Alt/Meta/Ctrl bit on this very event, handle editing/nav keys
                # directly so the first keypress after Alt+Shift / Win+Space is never lost.
                if had_stuck and not ctrl_down and not alt_down and not meta_down:
                    if key == _mas_ai_pg.K_DELETE:
                        if self.caret_pos < l:
                            new_content = self.content[0:self.caret_pos] + self.content[self.caret_pos + 1:l]
                            self.update_text(new_content, self.editable)
                        renpy.display.render.redraw(self, 0)
                        raise renpy.display.core.IgnoreEvent()

                    elif key == _mas_ai_pg.K_LEFT:
                        if self.caret_pos > 0:
                            self.caret_pos -= 1
                            self.update_text(self.content, self.editable)
                        renpy.display.render.redraw(self, 0)
                        raise renpy.display.core.IgnoreEvent()

                    elif key == _mas_ai_pg.K_RIGHT:
                        if self.caret_pos < l:
                            self.caret_pos += 1
                            self.update_text(self.content, self.editable)
                        renpy.display.render.redraw(self, 0)
                        raise renpy.display.core.IgnoreEvent()

                    elif key == _mas_ai_pg.K_HOME:
                        self.caret_pos = 0
                        self.update_text(self.content, self.editable)
                        renpy.display.render.redraw(self, 0)
                        raise renpy.display.core.IgnoreEvent()

                    elif key == _mas_ai_pg.K_END:
                        self.caret_pos = l
                        self.update_text(self.content, self.editable)
                        renpy.display.render.redraw(self, 0)
                        raise renpy.display.core.IgnoreEvent()

                    elif key in (_mas_ai_pg.K_RETURN, _mas_ai_pg.K_KP_ENTER):
                        content = self.content
                        if self.edit_text:
                            content = content[0:self.caret_pos] + self.edit_text + self.content[self.caret_pos:]
                        if self.value:
                            return self.value.enter()
                        if not self.changed:
                            return content

            return _mas_ai_orig_input_event(self, ev, x, y, st)

        _mas_ai_input_cls.event = _mas_ai_patched_input_event
        _mas_ai_input_cls._mas_ai_input_fix_installed = True
