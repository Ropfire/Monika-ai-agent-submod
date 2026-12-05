# -*- coding: utf-8 -*-
# Monika AI Agent - Spaceroom Chat, Memories & Proactivity Integration
# Compatible with Ren'Py 6.99 (Python 2.7.10)

default persistent._mas_ai_proactive_enabled = True
default persistent._mas_ai_proactive_interval_min = 600   # 10 минут тишины (600 сек)
default persistent._mas_ai_proactive_interval_max = 1800  # 30 минут тишины (1800 сек)
default persistent._mas_ai_afk_protection = True
default persistent._mas_ai_afk_threshold = 900           # 15 минут бездействия мыши
default persistent._mas_ai_telemetry_heartbeat_enabled = True
default persistent._mas_ai_telemetry_heartbeat_interval = 60  # секунд
default persistent._mas_ai_tools_enabled = True
default persistent._mas_ai_voice_enabled = False
default persistent._mas_ai_tts_prefetch_mode = "all_blocking"
default persistent._mas_ai_tts_prefetch_v2_migrated = False
default persistent._mas_ai_vision_privacy = False
default persistent._mas_ai_vision_monitor_mode = "primary"
default persistent._mas_ai_backend_url = "http://192.168.0.40:23334"
default persistent._mas_ai_failed_draft = u""

init python:
    try:
        if not getattr(persistent, "_mas_ai_tts_prefetch_v2_migrated", False):
            persistent._mas_ai_tts_prefetch_v2_migrated = True
            if getattr(persistent, "_mas_ai_tts_prefetch_mode", "first_then_bg") == "first_then_bg":
                persistent._mas_ai_tts_prefetch_mode = "all_blocking"
    except Exception:
        pass

init -2 python:
    import time
    import random
    import json
    import re
    import threading

    def mas_ai_copy_to_clipboard(text):
        """Копирует Unicode-строку в буфер обмена Windows через WinAPI (Python 2.7)."""
        if not text:
            return False
        try:
            import ctypes
            if not isinstance(text, unicode):
                text = text.decode("utf-8", "ignore")
            data = (text + u"\x00").encode("utf-16-le")
            kernel32 = ctypes.windll.kernel32
            user32 = ctypes.windll.user32
            kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
            kernel32.GlobalAlloc.restype = ctypes.c_void_p
            kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
            kernel32.GlobalLock.restype = ctypes.c_void_p
            kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
            kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
            user32.OpenClipboard.argtypes = [ctypes.c_void_p]
            user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
            user32.SetClipboardData.restype = ctypes.c_void_p

            if not user32.OpenClipboard(0):
                return False
            h_mem = None
            try:
                user32.EmptyClipboard()
                h_mem = kernel32.GlobalAlloc(0x0002, len(data))
                if not h_mem:
                    return False
                locked = kernel32.GlobalLock(h_mem)
                if not locked:
                    kernel32.GlobalFree(h_mem)
                    return False
                try:
                    ctypes.memmove(locked, data, len(data))
                finally:
                    kernel32.GlobalUnlock(h_mem)
                if not user32.SetClipboardData(13, h_mem):
                    kernel32.GlobalFree(h_mem)
                    return False
                return True
            finally:
                user32.CloseClipboard()
        except Exception:
            return False

    def mas_ai_save_failed_draft(text):
        """Сохраняет неотправленное сообщение в persistent и буфер обмена."""
        try:
            if not text:
                return False
            if not isinstance(text, unicode):
                text = text.decode("utf-8", "ignore")
            clean = text.strip()
            if not clean:
                return False
            persistent._mas_ai_failed_draft = clean
            mas_ai_copy_to_clipboard(clean)
            return True
        except Exception:
            return False

    def mas_ai_clear_failed_draft():
        """Очищает сохранённый черновик после успешного ответа бэкенда."""
        try:
            if getattr(persistent, "_mas_ai_failed_draft", u""):
                persistent._mas_ai_failed_draft = u""
        except Exception:
            pass

    try:
        import requests
    except ImportError:
        requests = None

    try:
        import urllib2
    except ImportError:
        urllib2 = None

    class MasAiWorkerThread(threading.Thread):
        """
        Фоновый поток ОС для выполнения сетевых HTTP-запросов к бэкенду без блокировки GUI Ren'Py.
        """
        def __init__(self, target, args=(), kwargs=None):
            threading.Thread.__init__(self)
            self.target = target
            self.args = args
            self.kwargs = kwargs or {}
            self.result = None
            self.daemon = True

        def run(self):
            try:
                self.result = self.target(*self.args, **self.kwargs)
            except Exception as e:
                try:
                    store.mas_submod_utils.submod_log.debug("MasAiWorkerThread exception: {}".format(e))
                except Exception:
                    pass
                self.result = None

    _mas_ai_thinking_detail = u""
    _mas_ai_thinking_box = [u""]
    _mas_ai_thinking_override = [u""]

    def _mas_ai_wait_voice_batch(base_url, headers, segments, max_wait=240.0):
        """
        Ждёт завершения пакетного синтеза всех клипов в ответе Моники,
        обновляя живой подзаголовок статуса ('озвучивает реплику 2/6...').
        """
        if not segments or not hasattr(segments, "__iter__") or isinstance(segments, basestring):
            return
        clip_ids = []
        for seg in segments:
            if hasattr(seg, "get"):
                cid = seg.get("audio_id")
                if cid:
                    clip_ids.append(str(cid))
        if not clip_ids:
            return

        total = len(clip_ids)
        _mas_ai_thinking_override[0] = u"готовит озвучку (0/{})...".format(total)
        req_headers = {"User-Agent": "MAS-MonikaAI/1.0"}
        api_auth = mas_ai_api_authorization(base_url)
        if api_auth:
            req_headers["Authorization"] = api_auth
        elif hasattr(headers, "get") and headers.get("Authorization"):
            req_headers["Authorization"] = headers.get("Authorization")
        deadline = time.time() + float(max_wait)
        batch_url = base_url.rstrip("/") + "/api/voice/batch/status?ids=" + ",".join(clip_ids) + "&wait=2.0"
        sess = None
        if requests is not None:
            try:
                sess = requests.Session()
            except Exception:
                sess = None
        try:
            while time.time() < deadline:
                if not getattr(persistent, "_mas_ai_voice_enabled", False):
                    break
                data = None
                if requests is not None:
                    resp = None
                    try:
                        caller = sess if sess is not None else requests
                        resp = caller.get(batch_url, headers=req_headers, timeout=6.0, allow_redirects=False)
                        if resp.status_code == 200:
                            data = resp.json()
                    except Exception:
                        data = None
                    finally:
                        if resp is not None:
                            try:
                                resp.close()
                            except Exception:
                                pass
                elif urllib2 is not None:
                    handler = None
                    try:
                        req = urllib2.Request(batch_url, headers=req_headers)
                        handler = mas_ai_urlopen_no_redirect(req, timeout=6.0)
                        if handler.getcode() == 200:
                            data = json.loads(handler.read().decode("utf-8", "ignore"))
                    except Exception:
                        data = None
                    finally:
                        if handler is not None:
                            try:
                                handler.close()
                            except Exception:
                                pass

                if data and hasattr(data, "get"):
                    lbl = data.get("status_label") or u""
                    if lbl:
                        if not isinstance(lbl, unicode):
                            try:
                                lbl = str(lbl).decode("utf-8", "ignore")
                            except Exception:
                                lbl = u""
                        if lbl:
                            _mas_ai_thinking_override[0] = lbl
                    if bool(data.get("all_done", False)):
                        break
                time.sleep(0.25)
        finally:
            if sess is not None:
                try:
                    sess.close()
                except Exception:
                    pass
            _mas_ai_thinking_override[0] = u""

    def _mas_ai_thinking_log(msg):
        try:
            if isinstance(msg, unicode):
                store.mas_submod_utils.submod_log.info(msg)
            else:
                store.mas_submod_utils.submod_log.info(str(msg).decode("utf-8", "replace"))
        except Exception:
            try:
                store.mas_submod_utils.submod_log.info(repr(msg))
            except Exception:
                pass

    def _mas_ai_poll_thinking_status(stop_event):
        """Опрашивает GET /api/agent/status пока Моника думает, обновляя _mas_ai_thinking_box[0]."""
        sess = None
        polls = 0
        last_err = None
        if requests is not None:
            try:
                sess = requests.Session()
            except Exception:
                sess = None
        _mas_ai_thinking_log(u"[AI Thinking] poll started")
        try:
            while not stop_event.is_set():
                try:
                    override_lbl = _mas_ai_thinking_override[0]
                    if override_lbl:
                        if _mas_ai_thinking_box[0] != override_lbl:
                            _mas_ai_thinking_log(u"[AI Thinking] status=" + override_lbl)
                        _mas_ai_thinking_box[0] = override_lbl
                        store._mas_ai_thinking_detail = override_lbl
                        stop_event.wait(0.20)
                        continue
                    base_url = mas_ai_backend_base_url()
                    url = base_url.rstrip("/") + "/api/agent/status"
                    headers = {"User-Agent": "MAS-MonikaAI/1.0"}
                    api_auth = mas_ai_api_authorization(base_url)
                    if api_auth:
                        headers["Authorization"] = api_auth
                    label = u""
                    http_code = None
                    if requests is not None:
                        resp = None
                        try:
                            caller = sess if sess is not None else requests
                            resp = caller.get(url, headers=headers, timeout=1.5, allow_redirects=False)
                            polls += 1
                            http_code = resp.status_code
                            if http_code == 200:
                                data = resp.json()
                                if hasattr(data, "get") and data.get("label"):
                                    raw_lbl = data.get("label")
                                    label = raw_lbl if isinstance(raw_lbl, unicode) else str(raw_lbl).decode("utf-8", "ignore")
                        finally:
                            if resp is not None:
                                try:
                                    resp.close()
                                except Exception:
                                    pass
                    elif urllib2 is not None:
                        handler = None
                        try:
                            req = urllib2.Request(url, headers=headers)
                            handler = mas_ai_urlopen_no_redirect(req, timeout=1.5)
                            polls += 1
                            http_code = handler.getcode()
                            if http_code == 200:
                                data = json.loads(handler.read().decode("utf-8", "ignore"))
                                if hasattr(data, "get") and data.get("label"):
                                    raw_lbl = data.get("label")
                                    label = raw_lbl if isinstance(raw_lbl, unicode) else str(raw_lbl).decode("utf-8", "ignore")
                        finally:
                            if handler is not None:
                                try:
                                    handler.close()
                                except Exception:
                                    pass
                    if polls == 1:
                        _mas_ai_thinking_log(u"[AI Thinking] poll1 code=%s label=%s" % (http_code, label or u"<empty>"))
                    if label and not stop_event.is_set():
                        if _mas_ai_thinking_box[0] != label:
                            _mas_ai_thinking_log(u"[AI Thinking] status=" + label)
                        _mas_ai_thinking_box[0] = label
                        store._mas_ai_thinking_detail = label
                except Exception as e:
                    err_s = repr(e)
                    if err_s != last_err:
                        last_err = err_s
                        _mas_ai_thinking_log("[AI Thinking] poll error: %s" % err_s)
                stop_event.wait(0.20)
        finally:
            if sess is not None:
                try:
                    sess.close()
                except Exception:
                    pass
            _mas_ai_thinking_log("[AI Thinking] poll stopped (polls=%d)" % polls)

    _mas_ai_thinking_dd_logged = [u""]
    _mas_ai_thinking_tick_seen = [u""]
    _mas_ai_active_worker = None

    def _mas_ai_thinking_status_dd(st, at):
        """DynamicDisplayable подзаголовка размышления: свежий Fixed+Text на каждом перерисовывании (как в voice_input)."""
        cur = _mas_ai_thinking_box[0] or getattr(store, "_mas_ai_thinking_detail", u"") or u"подбирает слова..."
        if not isinstance(cur, unicode):
            try:
                cur = str(cur).decode("utf-8", "ignore")
            except Exception:
                cur = u"подбирает слова..."
        if _mas_ai_thinking_dd_logged[0] != cur:
            _mas_ai_thinking_dd_logged[0] = cur
            _mas_ai_thinking_log(u"[AI Thinking] ui_draw=" + cur)
        box = Fixed(xsize=450, ysize=28)
        box.add(
            Text(
                cur,
                slow=False,
                substitute=False,
                xalign=0.5,
                yalign=0.5,
                size=14,
                color=str("#d8b4c8"),
                outlines=[(1, str("#33001a"), 0, 0)],
            )
        )
        return box, 0.12

    def _mas_ai_thinking_tick():
        w = _mas_ai_active_worker
        if w is not None and not w.is_alive():
            return True
        cur = _mas_ai_thinking_box[0] or getattr(store, "_mas_ai_thinking_detail", u"") or u"подбирает слова..."
        if cur != _mas_ai_thinking_tick_seen[0]:
            _mas_ai_thinking_tick_seen[0] = cur
            store._mas_ai_thinking_detail = cur
            renpy.restart_interaction()
        return None

    def mas_ai_call_with_thinking(target_func, *args, **kwargs):
        """
        Запускает сетевой запрос в отдельном потоке и гарантированно убирает
        плашку ожидания, даже если start/pause/say бросят исключение.
        Отмена интерфейса не отменяет уже отправленный серверный запрос.
        """
        global _mas_ai_active_worker
        worker = MasAiWorkerThread(target_func, args=args, kwargs=kwargs)
        stop_poll = threading.Event()
        poller = threading.Thread(target=_mas_ai_poll_thinking_status, args=(stop_poll,))
        poller.daemon = True
        try:
            _mas_ai_thinking_box[0] = u"подбирает слова..."
            store._mas_ai_thinking_detail = _mas_ai_thinking_box[0]
            _mas_ai_thinking_dd_logged[0] = u""
            _mas_ai_thinking_tick_seen[0] = _mas_ai_thinking_box[0]
            _mas_ai_active_worker = worker
            worker.start()
            poller.start()
            while worker.is_alive():
                try:
                    renpy.call_screen("mas_ai_thinking")
                except Exception as e:
                    _mas_ai_thinking_log("[AI Thinking] call_screen fallback: %r" % (e,))
                    try:
                        renpy.show_screen("mas_ai_thinking")
                    except Exception:
                        pass
                    renpy.pause(0.15, hard=True)
            return worker.result
        finally:
            _mas_ai_active_worker = None
            stop_poll.set()
            _mas_ai_thinking_box[0] = u""
            store._mas_ai_thinking_detail = u""
            _mas_ai_thinking_dd_logged[0] = u""
            _mas_ai_thinking_tick_seen[0] = u""
            try:
                renpy.hide_screen("mas_ai_thinking")
            except Exception:
                pass

    # Временная метка следующей спонтанной реплики Моники
    mas_ai_next_proactive_time = None
    mas_ai_unanswered_streak = 0
    mas_ai_last_telemetry_time = 0
    mas_ai_telemetry_worker = None
    _mas_ai_action_log_lock = threading.Lock()

    def mas_ai_log_action(action, details=None, status="ok"):
        """
        Логирует каждое клиентское действие в submod_log и в JSONL-файл
        log/monika_client_actions.log (строго Python 2.7, fail-safe, без секретов).
        """
        import os
        safe_details = details if isinstance(details, dict) else {}
        record = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "category": "client",
            "action": action,
            "status": status,
            "details": safe_details,
        }
        try:
            line = json.dumps(record, ensure_ascii=False)
        except Exception:
            try:
                line = json.dumps({"ts": record["ts"], "action": str(action), "status": str(status)})
            except Exception:
                return
        try:
            store.mas_submod_utils.submod_log.info("[MONIKA_ACTION] {}".format(line.encode("utf-8") if isinstance(line, unicode) else line))
        except Exception:
            pass
        try:
            basedir = getattr(renpy.config, "basedir", None)
            if basedir:
                log_dir = os.path.join(basedir, "log")
                if not os.path.isdir(log_dir):
                    os.makedirs(log_dir)
                log_path = os.path.join(log_dir, "monika_client_actions.log")
                with _mas_ai_action_log_lock:
                    if os.path.isfile(log_path) and os.path.getsize(log_path) > 5 * 1024 * 1024:
                        bak = log_path + ".1"
                        if os.path.isfile(bak):
                            os.remove(bak)
                        os.rename(log_path, bak)
                    with open(log_path, "ab") as fh:
                        encoded = line.encode("utf-8") if isinstance(line, unicode) else line
                        fh.write(encoded + "\n")
        except Exception:
            pass

    def mas_ai_get_local_window_snapshot():
        """
        Снимает активное окно игрока прямо из клиента игры через WinAPI ctypes.
        Без скриншотов, без внешних скриптов, строго безопасно.
        """
        try:
            import sys, ctypes, ntpath
            from ctypes import wintypes
            if not sys.platform.startswith("win"):
                return None
            user32 = ctypes.windll.user32
            user32.GetForegroundWindow.restype = wintypes.HWND
            user32.GetWindow.restype = wintypes.HWND
            user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
            user32.IsWindowVisible.argtypes = [wintypes.HWND]
            user32.IsIconic.argtypes = [wintypes.HWND]
            kernel32 = ctypes.windll.kernel32
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

            def _inspect_hwnd(target_hwnd):
                if not target_hwnd:
                    return "", 0, None
                length = user32.GetWindowTextLengthW(target_hwnd)
                if length <= 0:
                    return "", 0, None
                buf = ctypes.create_unicode_buffer(min(max(length + 1, 2), 513))
                user32.GetWindowTextW(target_hwnd, buf, len(buf))
                w_title = buf.value.strip()
                if not w_title:
                    return "", 0, None
                w_pid = ctypes.c_ulong()
                user32.GetWindowThreadProcessId(target_hwnd, ctypes.byref(w_pid))
                w_proc = None
                h_proc = None
                try:
                    h_proc = kernel32.OpenProcess(0x1000, False, w_pid.value)
                    if h_proc:
                        image_path = ctypes.create_unicode_buffer(32768)
                        capacity = wintypes.DWORD(len(image_path))
                        if kernel32.QueryFullProcessImageNameW(h_proc, 0, image_path, ctypes.byref(capacity)):
                            w_proc = ntpath.basename(image_path.value)
                except Exception:
                    pass
                finally:
                    if h_proc:
                        kernel32.CloseHandle(h_proc)
                return w_title, int(w_pid.value), w_proc

            hwnd = user32.GetForegroundWindow()
            if not hwnd:
                return None
            title, pid_val, process_name = _inspect_hwnd(hwnd)
            pid = ctypes.c_ulong(pid_val)
            system = {}
            try:
                class MemoryStatus(ctypes.Structure):
                    _fields_ = [
                        ("dwLength", wintypes.DWORD),
                        ("dwMemoryLoad", wintypes.DWORD),
                        ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)
                    ]
                status = MemoryStatus()
                status.dwLength = ctypes.sizeof(status)
                if kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                    system["memory_used_percent"] = float(status.dwMemoryLoad)
                idle = ctypes.c_ulonglong()
                kernel = ctypes.c_ulonglong()
                user = ctypes.c_ulonglong()
                if kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
                    current = (idle.value, kernel.value + user.value)
                    previous = getattr(mas_ai_get_local_window_snapshot, "_cpu_times", None)
                    mas_ai_get_local_window_snapshot._cpu_times = current
                    if previous is not None:
                        total_delta = current[1] - previous[1]
                        idle_delta = current[0] - previous[0]
                        if total_delta > 0 and idle_delta >= 0:
                            system["cpu_percent"] = max(0.0, min(100.0, 100.0 * (total_delta - idle_delta) / total_delta))
            except Exception:
                pass
            return {
                "window": {
                    "title": title,
                    "pid": int(pid.value) if pid.value else None,
                    "process": process_name
                },
                "system": system
            }
        except Exception:
            return None

    # Переменные для AFK-детектора активности игрока
    mas_ai_last_mouse_pos = None
    mas_ai_last_user_activity = time.time()
    mas_ai_last_mouse_check_time = 0

    def mas_ai_update_activity():
        """
        Обновляет временную метку активности игрока при движении курсора мыши.
        Оптимизировано: опрос renpy.get_mouse_pos() не чаще одного раза в 2.5 секунды.
        """
        global mas_ai_last_mouse_pos, mas_ai_last_user_activity, mas_ai_last_mouse_check_time
        now = time.time()
        if (now - mas_ai_last_mouse_check_time) < 2.5:
            return
        mas_ai_last_mouse_check_time = now
        try:
            curr_pos = renpy.get_mouse_pos()
            if mas_ai_last_mouse_pos is None:
                mas_ai_last_mouse_pos = curr_pos
                mas_ai_last_user_activity = now
            elif curr_pos != mas_ai_last_mouse_pos:
                mas_ai_last_mouse_pos = curr_pos
                mas_ai_last_user_activity = now
        except Exception:
            pass

    def mas_ai_is_player_afk():
        """
        Проверяет, отошёл ли игрок от компьютера (AFK).
        Возвращает True, если прошло больше threshold секунд без движения мыши.
        """
        if not getattr(persistent, "_mas_ai_afk_protection", True):
            return False
        threshold = getattr(persistent, "_mas_ai_afk_threshold", 900)
        return (time.time() - mas_ai_last_user_activity) > threshold

    def mas_ai_is_skip_response(text):
        """
        Единая функция проверки, является ли ответ игрока сигналом к пропуску/тишине.
        Срабатывает на пустую строку, 'nevermind', 'выход', 'отмена', 'cancel', 'стоп', 'промолчать' и т.д.
        Строго Unicode-safe для Python 2.7.10.
        """
        if not text:
            return True
        try:
            if isinstance(text, str):
                clean = text.decode("utf-8", "ignore").strip().lower()
            else:
                clean = unicode(text).strip().lower()
        except Exception:
            try:
                clean = unicode(text).strip().lower()
            except Exception:
                clean = u""

        skip_words = (
            u"nevermind", u"never mind", u"выход", u"отмена", u"cancel",
            u"стоп", u"stop", u"промолчать", u"завершить", u"хватит", u"нет",
            u"exit", u"quit", u"close", u"pass"
        )
        return (not clean) or (clean in skip_words)

    def mas_ai_split_message_chunks(text, max_len=180):
        """
        Разбивает длинный ответ AI на аккуратные части (по 1-2 предложения или части сложных предложений, не более max_len символов),
        чтобы текст идеально помещался в окно диалога MAS без наложения и переполнения.
        Многоуровневое разделение: сначала по предложениям (. ! ? \n), затем при необходимости по пунктуации (, ; : —),
        и лишь в крайнем случае по словам.
        """
        if not text:
            return []
        if not isinstance(text, unicode):
            try:
                text = text.decode('utf-8')
            except Exception:
                text = text.decode('latin1', 'replace')
        if len(text) <= max_len:
            return [text]

        # 1. Первичное деление по предложениям (. ! ? \n)
        raw_sentences = re.findall(ur'.+?(?:(?<=[.!?])(?=[\s\n]|$)|(?<=\n)|$)', text, re.DOTALL)
        raw_sentences = [s.strip() for s in raw_sentences if s.strip()]
        if not raw_sentences:
            raw_sentences = [text]

        # 2. Если отдельное предложение длиннее max_len, делим по частям сложного предложения (, ; : —)
        split_units = []
        for s in raw_sentences:
            if len(s) <= max_len:
                split_units.append(s)
            else:
                clauses = re.findall(ur'.+?(?:(?<=[,;:\u2014\u2013\-])(?=[\s]|$)|$)', s)
                clauses = [c.strip() for c in clauses if c.strip()]
                if not clauses:
                    clauses = [s]
                for c in clauses:
                    if len(c) <= max_len:
                        split_units.append(c)
                    else:
                        words = c.split(u" ")
                        w_sub = u""
                        for w in words:
                            if not w:
                                continue
                            if w_sub and (len(w_sub) + 1 + len(w) > max_len):
                                split_units.append(w_sub)
                                w_sub = w
                            else:
                                w_sub = (w_sub + u" " + w) if w_sub else w
                        if w_sub:
                            split_units.append(w_sub)

        # 3. Аккуратно объединяем части в комфортные блоки до max_len
        chunks = []
        current = u""
        for unit in split_units:
            unit = unit.strip()
            if not unit:
                continue
            if current and (len(current) + 1 + len(unit) > max_len):
                chunks.append(current)
                current = unit
            else:
                current = (current + u" " + unit) if current else unit

        if current:
            chunks.append(current)

        return chunks if chunks else [text]

    def _mas_ai_escape_percent(text):
        """Экранирует одиночный '%' в '%%' для Ren'Py 6.99 (what % tag_quoting_dict)."""
        if not text:
            return u""
        return re.sub(ur"(?<!%)%(?!%)", u"%%", text)

    def mas_ai_speak_multiline(text, max_len=180):
        """
        Последовательно отображает части сообщения в окне диалога MAS через renpy.say.
        """
        if not text:
            return
        chunks = mas_ai_split_message_chunks(text, max_len=max_len)
        for c in chunks:
            renpy.say(m, _mas_ai_escape_percent(c))

    def mas_ai_escape_text(text):
        """
        Экранирует пользовательский текст для renpy.say: '%' -> '%%', '[', '{'.
        """
        if text is None:
            return u""
        if not isinstance(text, unicode):
            try:
                text = text.decode('utf-8')
            except Exception:
                text = text.decode('latin1', 'replace')
        return _mas_ai_escape_percent(text).replace(u"[", u"[[").replace(u"{", u"{{")

    def mas_ai_display_player_reply(text):
        """
        Отображает реплику игрока в окне диалога от имени персонажа mc (игрока)
        и автоматически фиксирует её в журнале истории Ren'Py (_history_list).
        """
        if not text:
            return
        safe_text = mas_ai_escape_text(text)
        sayer = getattr(store, "mc", None)
        if sayer is not None:
            renpy.say(sayer, safe_text)
        else:
            renpy.say(getattr(store, "player", "Player"), safe_text)

    def mas_ai_reset_proactive_timer(min_delay=None, max_delay=None, backoff=False):
        """
        Сбрасывает и откладывает таймер тишины Моники на случайный интервал (по умолчанию 10-30 минут).
        Вызывается при активности игрока или после завершения диалогов.
        При backoff=True плавно увеличивает паузу, если игрок занят или нажал «Промолчать».
        """
        global mas_ai_next_proactive_time, mas_ai_unanswered_streak
        if min_delay is None:
            min_delay = getattr(persistent, "_mas_ai_proactive_interval_min", 600)
        if max_delay is None:
            max_delay = getattr(persistent, "_mas_ai_proactive_interval_max", 1800)

        min_sec = max(60, int(min_delay))
        max_sec = max(min_sec, int(max_delay))
        delay = random.randint(min_sec, max_sec)

        if backoff:
            mas_ai_unanswered_streak = min(4, mas_ai_unanswered_streak + 1)
            multiplier = 1.0 + (0.5 * mas_ai_unanswered_streak)
            delay = int(delay * multiplier)
        else:
            mas_ai_unanswered_streak = 0

        mas_ai_next_proactive_time = time.time() + delay
        return mas_ai_next_proactive_time

    def _mas_ai_restore_safe_tags(text):
        """Восстанавливает только безопасные нативные теги выделения {i}, {/i}, {b}, {/b} после экранирования."""
        if not text:
            return text
        for _esc, _tag in (
            (u"{{i}}", u"{i}"),
            (u"{{/i}}", u"{/i}"),
            (u"{{b}}", u"{b}"),
            (u"{{/b}}", u"{/b}"),
            (u"{{i}", u"{i}"),
            (u"{{/i}", u"{/i}"),
            (u"{{b}", u"{b}"),
            (u"{{/b}", u"{/b}"),
        ):
            text = text.replace(_esc, _tag)
        return text

    def mas_ai_prepare_for_renpy(text):
        """
        Готовит текст к показу. При ошибке подготовки возвращает локально
        экранированный текст, а не сырой ответ модели (fail-closed).
        Сохраняет безопасные теги {i}/{b} для нативного форматирования Ren'Py.
        """
        try:
            ai = store.maica.maica_instance
            prepared = ai.prepare_message_for_renpy(text, add_pause=False)
            if prepared:
                return _mas_ai_escape_percent(_mas_ai_restore_safe_tags(prepared))
        except Exception:
            store.mas_submod_utils.submod_log.debug(
                "prepare_message_for_renpy failed; using local escaping"
            )
        return _mas_ai_escape_percent(_mas_ai_restore_safe_tags(mas_ai_escape_text(text)))

    def mas_ai_flatten_dialogue_boxes(segments, fallback_text=None, fallback_exp="1eua"):
        """
        Разворачивает сегменты ответа в плоский список диалоговых окон:
        [{"expression": exp, "text": chunk_text, "keep_expression": bool, "audio_id": str|None}, ...].
        Использует duck-typing (совместимо с RevertableList/RevertableDict в Ren'Py 6.99).
        """
        boxes = []
        if segments and hasattr(segments, "__iter__") and not isinstance(segments, basestring):
            for seg in segments:
                if not hasattr(seg, "get"):
                    continue
                exp = seg.get("expression") or fallback_exp
                keep_exp = bool(seg.get("keep_expression", False))
                audio_id = seg.get("audio_id")
                txt = seg.get("text", "")
                if txt:
                    chunks = mas_ai_split_message_chunks(
                        mas_ai_prepare_for_renpy(txt), max_len=180
                    )
                    for idx, c in enumerate(chunks):
                        if c:
                            boxes.append({
                                "expression": exp,
                                "text": c,
                                "keep_expression": keep_exp if idx == 0 else True,
                                "audio_id": audio_id if idx == 0 else None,
                            })
            if boxes:
                try:
                    store.mas_submod_utils.submod_log.info(
                        "AI flatten ok: {} boxes -> {}".format(
                            len(boxes), [(str(b["expression"]), b["keep_expression"]) for b in boxes]
                        )
                    )
                except Exception:
                    pass
                return boxes
        if fallback_text:
            chunks = mas_ai_split_message_chunks(
                mas_ai_prepare_for_renpy(fallback_text), max_len=180
            )
            for idx, c in enumerate(chunks):
                if c:
                    boxes.append({
                        "expression": fallback_exp,
                        "text": c,
                        "keep_expression": idx > 0,
                        "audio_id": None,
                    })
        return boxes

    def mas_ai_speak_boxes(boxes):
        """Озвучивает и выводит готовый список диалоговых окон с поддержкой keep_expression и batch audio_id."""
        voice_fn = globals().get("mas_ai_try_play_voice")
        last_exp = None
        for box in boxes:
            if isinstance(box, dict):
                exp = box.get("expression") or "1eua"
                txt = box.get("text") or u""
                keep_exp = bool(box.get("keep_expression", False))
                audio_id = box.get("audio_id")
            else:
                exp, txt = box
                keep_exp = False
                audio_id = None

            if not txt:
                continue

            if exp and ((not keep_exp) and exp != last_exp or last_exp is None):
                _exp_str = str(exp)
                try:
                    renpy.show("monika " + _exp_str)
                    last_exp = exp
                    try:
                        store.mas_submod_utils.submod_log.info(
                            "AI box sprite shown: monika {} (keep={})".format(_exp_str, keep_exp)
                        )
                    except Exception:
                        pass
                except Exception as _show_err:
                    try:
                        store.mas_submod_utils.submod_log.warning(
                            "AI box sprite failed: monika {} -> {}".format(_exp_str, _show_err)
                        )
                        renpy.show("monika 1eua")
                        last_exp = "1eua"
                    except Exception:
                        pass

            spoken_clean = txt.replace(u"%%", u"%")
            store._mas_ai_last_spoken = {
                "text": spoken_clean,
                "emotion": exp,
                "audio_id": audio_id,
                "local_play_path": None,
            }
            try:
                _own_list = getattr(store, "_mas_ai_own_texts", None)
                if _own_list is None:
                    _own_list = []
                    store._mas_ai_own_texts = _own_list
                _strip_fn = globals().get("_mas_ai_strip_renpy_tags")
                _clean_own = _strip_fn(spoken_clean) if _strip_fn is not None else unicode(spoken_clean)
                if _clean_own:
                    _own_list.append(_clean_own)
                    if len(_own_list) > 40:
                        del _own_list[:-40]
            except Exception:
                pass

            if voice_fn is not None:
                try:
                    voice_fn(spoken_clean, emotion=exp, audio_id=audio_id)
                except Exception:
                    pass
            renpy.say(m, _mas_ai_escape_percent(txt))

    def mas_ai_speak_segments(segments, fallback_text=None, fallback_exp="1eua"):
        """
        Последовательно отображает части реплики со сменой эмоций и поз Моники на лету.
        """
        voice_fn = globals().get("mas_ai_try_play_voice")
        _py_list = getattr(store, "python_list", list)
        if segments and isinstance(segments, (_py_list, list, tuple)) and len(segments) > 0:
            for seg in segments:
                if not hasattr(seg, "get"):
                    continue
                exp = seg.get("expression") or fallback_exp
                txt = seg.get("text", "")
                if txt:
                    renpy.show("monika {}".format(exp))
                    if voice_fn is not None:
                        try:
                            voice_fn(txt, emotion=exp)
                        except Exception:
                            pass
                    chunks = mas_ai_split_message_chunks(
                        mas_ai_prepare_for_renpy(txt), max_len=180
                    )
                    for c in chunks:
                        renpy.say(m, _mas_ai_escape_percent(c))
            return

        if fallback_text:
            renpy.show("monika {}".format(fallback_exp))
            if voice_fn is not None:
                try:
                    voice_fn(fallback_text, emotion=fallback_exp)
                except Exception:
                    pass
            mas_ai_speak_multiline(
                mas_ai_prepare_for_renpy(fallback_text), max_len=180
            )

    def mas_ai_backend_base_url():
        import os
        return os.environ.get("MONIKA_BACKEND_URL") or getattr(persistent, "_mas_ai_backend_url", None) or "http://192.168.0.40:23334"

    def mas_ai_urlopen_no_redirect(request, timeout):
        class NoRedirect(urllib2.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                raise ValueError("Backend redirects are disabled")
        return urllib2.build_opener(NoRedirect()).open(request, timeout=timeout)

    def mas_ai_telemetry_endpoint_allowed(base_url):
        import os
        import socket
        import urlparse
        try:
            url = urlparse.urlsplit(base_url)
            if not url.hostname or url.username or url.password or url.query or url.fragment:
                return False
            if url.scheme == "https":
                return True
            if url.scheme != "http":
                return False
            if url.hostname in ("localhost", "127.0.0.1", "::1"):
                return True
            lan_flag = os.environ.get("MONIKA_TELEMETRY_ALLOW_LAN_HTTP")
            if lan_flag == "0":
                return False
            default_pairing = os.path.join(os.path.expanduser("~"), ".monika", "monika-pairing.txt")
            if lan_flag != "1" and not os.path.isfile(default_pairing):
                return False
            packed = socket.inet_aton(url.hostname)
            if socket.inet_ntoa(packed) != url.hostname:
                return False
            first, second = ord(packed[0]), ord(packed[1])
            return first == 10 or (first == 172 and 16 <= second <= 31) or (first == 192 and second == 168)
        except Exception:
            return False

    def mas_ai_telemetry_authorization():
        import os
        token = os.environ.get("MONIKA_TELEMETRY_TOKEN", "")
        if not token:
            path = os.environ.get("MONIKA_TELEMETRY_TOKEN_FILE")
            if not path:
                candidate = os.path.join(os.path.expanduser("~"), ".monika", "monika-pairing.txt")
                if os.path.isfile(candidate):
                    path = candidate
            if path:
                try:
                    with open(path, "rb") as handle:
                        raw = handle.read(4097)
                    if len(raw) > 4096:
                        return None
                    token = raw.strip()
                except Exception:
                    return None
        if not token or not 32 <= len(token) <= 4096:
            return None
        if any(ord(char) < 33 or ord(char) > 126 for char in token):
            return None
        return "Bearer " + token

    def _mas_ai_send_client_telemetry_worker():
        """Фоновая отправка снимка окна/системы без генерации реплики."""
        base_url = mas_ai_backend_base_url()
        if not mas_ai_telemetry_endpoint_allowed(base_url):
            return False
        authorization = mas_ai_telemetry_authorization()
        if not authorization:
            return False
        snapshot = mas_ai_get_local_window_snapshot()
        if not snapshot:
            return False
        url = base_url.rstrip("/") + "/api/perception/client-heartbeat"
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "MAS-MonikaAI/1.0",
            "Authorization": authorization,
        }
        try:
            raw_payload = json.dumps(snapshot, ensure_ascii=False).encode("utf-8")
        except Exception:
            try:
                raw_payload = json.dumps(snapshot).encode("utf-8")
            except Exception:
                return False

        if requests is not None:
            resp = None
            try:
                resp = requests.post(url, data=raw_payload, headers=headers, timeout=5.0, allow_redirects=False)
                return resp.status_code == 200
            except Exception as e:
                store.mas_submod_utils.submod_log.debug(
                    "_mas_ai_send_client_telemetry_worker (requests) failed: {}".format(e)
                )
                return False
            finally:
                if resp is not None:
                    try:
                        resp.close()
                    except Exception:
                        pass

        if urllib2 is not None:
            handler = None
            try:
                req = urllib2.Request(url, data=raw_payload, headers=headers)
                handler = mas_ai_urlopen_no_redirect(req, timeout=5.0)
                return handler.getcode() == 200
            except Exception as e:
                store.mas_submod_utils.submod_log.debug(
                    "_mas_ai_send_client_telemetry_worker (urllib2) failed: {}".format(e)
                )
                return False
            finally:
                if handler is not None:
                    try:
                        handler.close()
                    except Exception:
                        pass
        return False

    def mas_ai_collect_native_history(limit=8):
        """
        Собирает последние нативные (не-LLM) реплики из store._history_list в MAS,
        отфильтровывая собственные AI-реплики Моники, чтобы LLM помнила именно
        последнюю нативную тему из игры.
        """
        entries = []
        try:
            hist = getattr(store, "_history_list", None)
            if not hist:
                return entries
            strip_fn = globals().get("_mas_ai_strip_renpy_tags")
            own_set = set(getattr(store, "_mas_ai_own_texts", None) or [])
            player_name = unicode(getattr(persistent, "playername", u"") or u"").strip().lower()
            for h in hist[-30:]:
                what = getattr(h, "what", u"")
                if not what:
                    continue
                clean_what = strip_fn(what) if strip_fn is not None else unicode(what)
                if not clean_what or clean_what in own_set:
                    continue
                who = getattr(h, "who", None) or u"Моника"
                if not isinstance(who, unicode):
                    try:
                        who = who.decode("utf-8", "ignore")
                    except Exception:
                        who = u"Моника"
                # Пропускаем реплики игрока, добавленные в AI-чате через mas_ai_display_player_reply
                if player_name and who.strip().lower() == player_name:
                    continue
                entries.append({"who": who[:40], "what": clean_what[:220]})
            if len(entries) > limit:
                entries = entries[-limit:]
        except Exception:
            pass
        return entries

    def _mas_ai_get_proactive_thought_worker():
        """Внутренний сетевой запрос для получения мысли Моники."""
        base_url = mas_ai_backend_base_url()

        url = base_url.rstrip("/") + "/api/proactive"
        player_name, affection = mas_ai_current_profile()
        authorization = mas_ai_telemetry_authorization() if mas_ai_telemetry_endpoint_allowed(base_url) else None
        win_snap = mas_ai_get_local_window_snapshot() if authorization else None

        payload_dict = {
            "player_name": player_name,
            "location": "spaceroom",
        }
        if affection is not None:
            payload_dict["affection"] = affection
        ctx = {}
        if win_snap:
            ctx["client_telemetry"] = win_snap
        _geo = getattr(persistent, "mas_geolocation", None)
        if _geo and unicode(_geo).strip():
            ctx["geolocation"] = unicode(_geo).strip()[:80]
        ctx["use_tools"] = bool(getattr(persistent, "_mas_ai_tools_enabled", True))
        ctx["structured_dialogue"] = True
        ctx["voice_enabled"] = bool(getattr(persistent, "_mas_ai_voice_enabled", False))
        _prefetch = getattr(persistent, "_mas_ai_tts_prefetch_mode", "all_blocking") or "all_blocking"
        _wait_full_voice_batch = bool(ctx["voice_enabled"] and _prefetch == "all_blocking")
        ctx["tts_prefetch_mode"] = "bg_all" if _wait_full_voice_batch else _prefetch
        _mas_ai_thinking_override[0] = u""
        _mas_ai_thinking_log(u"[AI TTS] post_chat voice=%s pref=%s send=%s" % (ctx["voice_enabled"], _prefetch, ctx["tts_prefetch_mode"]))
        _w_snap_fn = getattr(store, "mas_ai_collect_wardrobe_snapshot", None)
        if _w_snap_fn is not None:
            try:
                ctx["wardrobe"] = _w_snap_fn()
                ctx["wardrobe_cooldown_ready"] = bool(getattr(store, "mas_ai_wardrobe_cooldown_ready", lambda: True)())
                ctx["autonomous_wardrobe"] = bool(getattr(persistent, "_mas_ai_autonomous_wardrobe", True))
                _ip_fn = getattr(store, "mas_ai_collect_intimacy_profile", None)
                if _ip_fn is not None:
                    _ip = _ip_fn()
                    if _ip:
                        ctx["intimacy_profile"] = _ip
            except Exception:
                pass
        _daily_w_fn = getattr(store, "mas_ai_check_daily_wardrobe_trigger", None)
        if _daily_w_fn is not None:
            try:
                _w_trig = _daily_w_fn()
                if _w_trig:
                    ctx["wardrobe_trigger"] = _w_trig
            except Exception:
                pass
        _nat_hist = mas_ai_collect_native_history(6)
        if _nat_hist:
            ctx["native_history"] = _nat_hist
        if ctx:
            payload_dict["context"] = ctx

        _req_timeout = 105.0 if (_prefetch == "all_blocking" and ctx["voice_enabled"]) else 65.0

        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "MAS-MonikaAI/1.0"
        }
        if authorization:
            headers["Authorization"] = authorization
        try:
            raw_payload = json.dumps(payload_dict, ensure_ascii=False).encode("utf-8")
        except Exception:
            raw_payload = json.dumps(payload_dict).encode("utf-8")

        # 1. Попытка через requests
        if requests is not None:
            resp = None
            try:
                resp = requests.post(url, data=raw_payload, headers=headers, timeout=65.0, allow_redirects=False)
                if resp.status_code == 200:
                    data = resp.json()
                    text = data.get("response", u"")
                    if text:
                        segs = data.get("segments", [])
                        if _wait_full_voice_batch:
                            _mas_ai_wait_voice_batch(base_url, headers, segs, max_wait=240.0)
                        return {
                            "response": text,
                            "expression": data.get("expression", "1eua"),
                            "segments": segs,
                            "actions": data.get("actions", []),
                            "await_input": bool(data.get("await_input", False))
                        }
            except Exception as e:
                store.mas_submod_utils.submod_log.debug(
                    "_mas_ai_get_proactive_thought_worker (requests) failed: {}".format(e)
                )
            finally:
                if resp is not None:
                    try:
                        resp.close()
                    except Exception:
                        pass

        # 2. Фолбэк через urllib2 только если модуля requests нет вообще:
        # после таймаута повтор запроса мог бы запустить вторую генерацию.
        if requests is None and urllib2 is not None:
            handler = None
            try:
                req = urllib2.Request(url, data=raw_payload, headers=headers)
                handler = mas_ai_urlopen_no_redirect(req, timeout=65.0)
                if handler.getcode() == 200:
                    raw_data = handler.read()
                    data = json.loads(raw_data)
                    text = data.get("response", u"")
                    if text:
                        segs = data.get("segments", [])
                        if _wait_full_voice_batch:
                            _mas_ai_wait_voice_batch(base_url, headers, segs, max_wait=240.0)
                        return {
                            "response": text,
                            "expression": data.get("expression", "1eua"),
                            "segments": segs,
                            "actions": data.get("actions", []),
                            "await_input": bool(data.get("await_input", False))
                        }
            except Exception as e:
                store.mas_submod_utils.submod_log.debug(
                    "_mas_ai_get_proactive_thought_worker (urllib2) failed: {}".format(e)
                )
            finally:
                if handler is not None:
                    try:
                        handler.close()
                    except Exception:
                        pass

        return None

    def mas_ai_get_proactive_thought():
        """
        Неблокирующий вызов получения мысли Моники с плашкой размышления.
        """
        _log_fn = globals().get("mas_ai_log_action")
        if _log_fn:
            _log_fn("client.proactive.request")
        res = mas_ai_call_with_thinking(_mas_ai_get_proactive_thought_worker)
        if _log_fn:
            _log_fn(
                "client.proactive.response",
                details={"ok": bool(res), "actions": (res.get("actions", []) if isinstance(res, dict) else [])},
                status="ok" if res else "error",
            )
        return res

    def mas_ai_current_profile():
        """
        Возвращает актуальные имя и привязанность из игры. Передавать их
        обязательно: иначе бэкенд может записать в память значения по умолчанию.
        """
        player_name = None
        try:
            player_name = getattr(store, "player", None)
        except Exception:
            player_name = None
        if isinstance(player_name, str):
            try:
                player_name = unicode(player_name, "utf-8")
            except UnicodeDecodeError:
                try:
                    player_name = unicode(player_name, "cp1251")
                except Exception:
                    player_name = unicode(player_name, "utf-8", "replace")
        if not player_name:
            player_name = "Player"

        affection = None
        try:
            affection = float(store._mas_getAffection())
        except Exception:
            affection = None
        return player_name, affection

    def mas_ai_find_weather(weather_name):
        """
        Находит объект погоды MAS по имени из белого списка бэкенда.
        Возвращает None, если такая погода в игре недоступна.
        """
        name = (weather_name or "").strip().lower()
        if name in ("clear", "def"):
            return store.mas_weather_def
        try:
            weather_map = store.mas_weather.WEATHER_MAP
        except Exception:
            return None
        for key, weather in weather_map.items():
            try:
                if unicode(key).lower() == name:
                    return weather
                if unicode(getattr(weather, "weather_id", "")).lower() == name:
                    return weather
            except Exception:
                continue
        return None

    def mas_ai_resolve_song(track_name):
        """
        Переводит имя трека из белого списка бэкенда в константу songs.
        Возвращает (найдено, песня). Для «стоп» найдено=True, а песня — None
        (FP_NO_SONG), поэтому нельзя проверять песню на истинность.
        """
        attributes = {
            "piano": "FP_PIANO_COVER",
            "monika": "FP_JUST_MONIKA",
            "your_reality": "FP_YOURE_REAL",
            "silence": "FP_THIRTY_MIN_OF_SILENCE",
            "stop": "FP_NO_SONG",
        }
        name = (track_name or "").strip().lower()
        attribute = attributes.get(name)
        if attribute is None:
            return (False, None)
        try:
            songs = store.songs
        except Exception:
            return (False, None)
        if not hasattr(songs, attribute):
            return (False, None)
        return (True, getattr(songs, attribute))

    def _mas_ai_post_chat_worker(message, request_id=None, extra_context=None):
        """Внутренний сетевой запрос отправки реплики игрока на бэкенд."""
        base_url = mas_ai_backend_base_url()

        url = base_url.rstrip("/") + "/api/chat"
        player_name, affection = mas_ai_current_profile()
        authorization = mas_ai_telemetry_authorization() if mas_ai_telemetry_endpoint_allowed(base_url) else None
        win_snap = mas_ai_get_local_window_snapshot() if authorization else None

        payload_dict = {
            "message": message,
            "location": "spaceroom",
            "player_name": player_name,
            "request_id": request_id or u"{}-{}".format(
                int(time.time() * 1000), random.randint(1000, 9999)
            )
        }
        if affection is not None:
            payload_dict["affection"] = affection
        ctx = {}
        if win_snap:
            ctx["client_telemetry"] = win_snap
        _geo = getattr(persistent, "mas_geolocation", None)
        if _geo and unicode(_geo).strip():
            ctx["geolocation"] = unicode(_geo).strip()[:80]
        ctx["use_tools"] = bool(getattr(persistent, "_mas_ai_tools_enabled", True))
        ctx["structured_dialogue"] = True
        ctx["voice_enabled"] = bool(getattr(persistent, "_mas_ai_voice_enabled", False))
        _prefetch = getattr(persistent, "_mas_ai_tts_prefetch_mode", "all_blocking") or "all_blocking"
        _wait_full_voice_batch = bool(ctx["voice_enabled"] and _prefetch == "all_blocking")
        ctx["tts_prefetch_mode"] = "bg_all" if _wait_full_voice_batch else _prefetch
        _mas_ai_thinking_override[0] = u""
        _mas_ai_thinking_log(u"[AI TTS] post_chat voice=%s pref=%s send=%s" % (ctx["voice_enabled"], _prefetch, ctx["tts_prefetch_mode"]))
        _w_snap_fn = getattr(store, "mas_ai_collect_wardrobe_snapshot", None)
        if _w_snap_fn is not None:
            try:
                ctx["wardrobe"] = _w_snap_fn()
                ctx["wardrobe_cooldown_ready"] = bool(getattr(store, "mas_ai_wardrobe_cooldown_ready", lambda: True)())
                ctx["autonomous_wardrobe"] = bool(getattr(persistent, "_mas_ai_autonomous_wardrobe", True))
                _ip_fn = getattr(store, "mas_ai_collect_intimacy_profile", None)
                if _ip_fn is not None:
                    _ip = _ip_fn()
                    if _ip:
                        ctx["intimacy_profile"] = _ip
            except Exception:
                pass
        _daily_w_fn = getattr(store, "mas_ai_check_daily_wardrobe_trigger", None)
        if _daily_w_fn is not None:
            try:
                _w_trig = _daily_w_fn()
                if _w_trig:
                    ctx["wardrobe_trigger"] = _w_trig
            except Exception:
                pass
        _nat_hist = mas_ai_collect_native_history(6)
        if _nat_hist:
            ctx["native_history"] = _nat_hist
        if isinstance(extra_context, dict):
            try:
                for _ek, _ev in extra_context.iteritems():
                    ctx[_ek] = _ev
            except Exception:
                pass
        if ctx:
            payload_dict["context"] = ctx

        _req_timeout = 120.0
        try:
            raw_payload = json.dumps(payload_dict, ensure_ascii=False).encode("utf-8")
        except Exception:
            raw_payload = json.dumps(payload_dict).encode("utf-8")

        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "MAS-MonikaAI/1.0"
        }
        if authorization:
            headers["Authorization"] = authorization

        # 1. Попытка через requests
        if requests is not None:
            resp = None
            try:
                resp = requests.post(url, data=raw_payload, headers=headers, timeout=_req_timeout, allow_redirects=False)
                if resp.status_code == 200:
                    data = resp.json()
                    text = data.get("response", u"")
                    if text:
                        segs = data.get("segments", [])
                        if _wait_full_voice_batch:
                            _mas_ai_wait_voice_batch(base_url, headers, segs, max_wait=240.0)
                        return {
                            "response": text,
                            "expression": data.get("expression", "1eua"),
                            "segments": segs,
                            "actions": data.get("actions", []),
                            "await_input": bool(data.get("await_input", False))
                        }
            except Exception as e:
                store.mas_submod_utils.submod_log.debug(
                    "_mas_ai_post_chat_worker (requests) failed: {}".format(e)
                )
            finally:
                if resp is not None:
                    try:
                        resp.close()
                    except Exception:
                        pass

        # 2. Фолбэк через urllib2 только при отсутствии requests:
        # повтор POST после таймаута создал бы вторую генерацию и второй факт.
        if requests is None and urllib2 is not None:
            handler = None
            try:
                req = urllib2.Request(url, data=raw_payload, headers=headers)
                handler = mas_ai_urlopen_no_redirect(req, timeout=_req_timeout)
                if handler.getcode() == 200:
                    raw_data = handler.read()
                    data = json.loads(raw_data)
                    text = data.get("response", u"")
                    if text:
                        segs = data.get("segments", [])
                        if _wait_full_voice_batch:
                            _mas_ai_wait_voice_batch(base_url, headers, segs, max_wait=240.0)
                        return {
                            "response": text,
                            "expression": data.get("expression", "1eua"),
                            "segments": segs,
                            "actions": data.get("actions", []),
                            "await_input": bool(data.get("await_input", False))
                        }
            except Exception as e:
                store.mas_submod_utils.submod_log.debug(
                    "_mas_ai_post_chat_worker (urllib2) failed: {}".format(e)
                )
            finally:
                if handler is not None:
                    try:
                        handler.close()
                    except Exception:
                        pass

        return None

    def mas_ai_post_chat(message):
        """
        Неблокирующая отправка реплики игрока на бэкенд с плашкой размышления.
        """
        _log_fn = globals().get("mas_ai_log_action")
        if _log_fn:
            _log_fn("client.chat.send", details={"msg_len": len(message or "")})
        res = mas_ai_call_with_thinking(_mas_ai_post_chat_worker, message)
        if _log_fn:
            _log_fn(
                "client.chat.response",
                details={"ok": bool(res), "actions": (res.get("actions", []) if isinstance(res, dict) else [])},
                status="ok" if res else "error",
            )
        return res

    # Счётчик актуальной реплики озвучки для защиты от устаревших клипов
    mas_ai_voice_seq = 0
    mas_ai_voice_slot = 0

    def mas_ai_api_authorization(base_url):
        """
        Возвращает Bearer-заголовок для REST API бэкенда (MONIKA_API_TOKEN),
        если токен задан и адрес разрешён политикой транспорта.
        """
        import os
        token = os.environ.get("MONIKA_API_TOKEN", "").strip()
        if not token:
            return None
        if len(token) > 4096 or any(ord(ch) < 33 or ord(ch) > 126 for ch in token):
            return None
        if not mas_ai_telemetry_endpoint_allowed(base_url):
            return None
        return "Bearer " + token

    def _mas_ai_voice_cache_paths(slot):
        """
        Возвращает (cache_dir, abs_path, play_path) для временного WAV-файла озвучки
        внутри config.gamedir, чтобы renpy.music.play гарантированно его находил.
        """
        import os
        filename = "monika_tts_{}.wav".format(int(slot) % 4)
        gamedir = getattr(renpy.config, "gamedir", None)
        if gamedir:
            cache_dir = os.path.join(gamedir, "Submods", "MAICA_ChatSubmod", "tts_cache")
            abs_path = os.path.join(cache_dir, filename)
            rel_path = "Submods/MAICA_ChatSubmod/tts_cache/" + filename
            return cache_dir, abs_path, rel_path
        savedir = getattr(renpy.config, "savedir", None)
        if savedir:
            abs_path = os.path.join(savedir, "monika_tts_last.wav")
            return savedir, abs_path, abs_path.replace("\\", "/")
        return None, None, None

    def _mas_ai_synthesize_voice_worker(text, emotion, seq_id, slot, audio_id=None, force=False):
        """
        Фоновый запрос озвучки:
        1) Если передан batch audio_id — пробует GET <backend>/api/voice/clip/<audio_id>.
        2) Иначе (или при 404/сбое) делает POST <backend>/api/voice/synthesize (с force для кнопки 'Озвучить').
        При любой ошибке или таймауте тихо завершается без блокировки диалога.
        """
        import os
        base_url = mas_ai_backend_base_url()
        url = base_url.rstrip("/") + "/api/voice/synthesize"

        if not isinstance(text, unicode):
            try:
                text = text.decode("utf-8", "ignore")
            except Exception:
                text = unicode(text)
        clean_text = text.strip()
        if not clean_text and not audio_id:
            return False

        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "MAS-MonikaAI/1.0",
        }
        api_auth = mas_ai_api_authorization(base_url)
        if api_auth:
            headers["Authorization"] = api_auth

        audio_bytes = None

        # 1. Пробуем забрать предгенерированный батч-клип по audio_id
        if audio_id:
            clip_url = base_url.rstrip("/") + "/api/voice/clip/" + str(audio_id) + "?timeout=180"
            if requests is not None:
                c_resp = None
                try:
                    c_resp = requests.get(
                        clip_url,
                        headers=headers,
                        timeout=185.0,
                        allow_redirects=False,
                    )
                    if c_resp.status_code == 200 and c_resp.content:
                        audio_bytes = c_resp.content
                except Exception:
                    audio_bytes = None
                finally:
                    if c_resp is not None:
                        try:
                            c_resp.close()
                        except Exception:
                            pass
            elif urllib2 is not None:
                c_handler = None
                try:
                    c_req = urllib2.Request(clip_url, headers=headers)
                    c_handler = mas_ai_urlopen_no_redirect(c_req, timeout=185.0)
                    if c_handler.getcode() == 200:
                        audio_bytes = c_handler.read()
                except Exception:
                    audio_bytes = None
                finally:
                    if c_handler is not None:
                        try:
                            c_handler.close()
                        except Exception:
                            pass

        # 2. Fallback на обычный POST /api/voice/synthesize
        if not audio_bytes and clean_text:
            payload_dict = {
                "text": clean_text,
                "emotion": emotion or "smile",
                "force": bool(force),
            }
            try:
                raw_payload = json.dumps(payload_dict, ensure_ascii=False).encode("utf-8")
            except Exception:
                try:
                    raw_payload = json.dumps(payload_dict).encode("utf-8")
                except Exception:
                    return False

            if requests is not None:
                resp = None
                try:
                    resp = requests.post(
                        url,
                        data=raw_payload,
                        headers=headers,
                        timeout=45.0,
                        allow_redirects=False,
                    )
                    if resp.status_code == 200:
                        audio_bytes = resp.content
                except Exception as e:
                    try:
                        store.mas_submod_utils.submod_log.debug(
                            "_mas_ai_synthesize_voice_worker (requests) failed: {}".format(e)
                        )
                    except Exception:
                        pass
                    return False
                finally:
                    if resp is not None:
                        try:
                            resp.close()
                        except Exception:
                            pass
            elif urllib2 is not None:
                handler = None
                try:
                    req = urllib2.Request(url, data=raw_payload, headers=headers)
                    handler = mas_ai_urlopen_no_redirect(req, timeout=45.0)
                    if handler.getcode() == 200:
                        audio_bytes = handler.read()
                except Exception as e:
                    try:
                        store.mas_submod_utils.submod_log.debug(
                            "_mas_ai_synthesize_voice_worker (urllib2) failed: {}".format(e)
                        )
                    except Exception:
                        pass
                    return False
                finally:
                    if handler is not None:
                        try:
                            handler.close()
                        except Exception:
                            pass

        # Проверяем актуальность реплики и корректный RIFF/WAVE заголовок
        if seq_id != mas_ai_voice_seq:
            return False
        if (not force) and (not getattr(persistent, "_mas_ai_voice_enabled", False)):
            return False
        if (
            not audio_bytes
            or len(audio_bytes) < 12
            or audio_bytes[:4] != b"RIFF"
            or audio_bytes[8:12] != b"WAVE"
        ):
            return False

        try:
            cache_dir, abs_path, play_path = _mas_ai_voice_cache_paths(slot)
            if not abs_path or not play_path:
                return False
            if cache_dir and not os.path.isdir(cache_dir):
                os.makedirs(cache_dir)
            with open(abs_path, "wb") as handle:
                handle.write(audio_bytes)
            if seq_id != mas_ai_voice_seq:
                return False
            if (not force) and (not getattr(persistent, "_mas_ai_voice_enabled", False)):
                return False

            # Сохраняем путь готового WAV для мгновенного повтора по кнопке 'Озвучить'
            try:
                last_spoken = getattr(store, "_mas_ai_last_spoken", None)
                if isinstance(last_spoken, dict):
                    last_spoken["local_play_path"] = play_path
                    last_spoken["local_abs_path"] = abs_path
            except Exception:
                pass

            renpy.music.play(play_path, channel="sound", loop=False)
            return True
        except Exception as e:
            try:
                store.mas_submod_utils.submod_log.debug(
                    "_mas_ai_synthesize_voice_worker playback failed: {}".format(e)
                )
            except Exception:
                pass
            return False

    def mas_ai_try_play_voice(text, emotion="smile", audio_id=None, force=False):
        """
        Неблокирующе запускает озвучку реплики Моники (из batch-клипа или /api/voice/synthesize).
        При force=False работает только при persistent._mas_ai_voice_enabled == True.
        При force=True (кнопка 'Озвучить' в quick_menu) озвучивает даже в Silent Mode.
        """
        global mas_ai_voice_seq, mas_ai_voice_slot
        if (not force) and (not getattr(persistent, "_mas_ai_voice_enabled", False)):
            return False
        if not text and not audio_id:
            return False
        try:
            mas_ai_voice_seq += 1
            mas_ai_voice_slot = (mas_ai_voice_slot + 1) % 4
            worker = MasAiWorkerThread(
                _mas_ai_synthesize_voice_worker,
                args=(text or u"", emotion or "smile", mas_ai_voice_seq, mas_ai_voice_slot, audio_id, bool(force)),
            )
            worker.start()
            return True
        except Exception:
            return False

    def _mas_ai_strip_renpy_tags(raw_text):
        """Убирает Ren'Py-теги {w}, {fast}, {i}, {nw} из текста перед озвучкой."""
        if not raw_text:
            return u""
        if not isinstance(raw_text, unicode):
            try:
                raw_text = raw_text.decode("utf-8", "ignore")
            except Exception:
                raw_text = unicode(raw_text)
        cleaned = re.sub(r"\{[^}]*\}", u"", raw_text)
        cleaned = re.sub(r"\s+", u" ", cleaned).strip()
        return cleaned

    def _mas_ai_quick_voice_cb():
        """
        Обработчик кнопки 'Озвучить' в нижней панели quick_menu.
        Работает всегда (включая Silent Mode через force=True):
        - для текущего AI-окна мгновенно повторяет скачанный WAV или забирает batch audio_id;
        - для обычной нативной реплики MAS отправляет текст на /api/voice/synthesize с force=True.
        """
        import os
        active_text = _mas_ai_strip_renpy_tags(getattr(store, "_mas_ai_active_say_text", u""))
        if not active_text:
            try:
                hist = getattr(store, "_history_list", None)
                if hist and len(hist) > 0:
                    active_text = _mas_ai_strip_renpy_tags(getattr(hist[-1], "what", u""))
            except Exception:
                pass
        if not active_text:
            return False

        # 1. Проверяем, совпадает ли текущая реплика с последним AI-окном (мгновенный повтор из WAV)
        last_spoken = getattr(store, "_mas_ai_last_spoken", None)
        if isinstance(last_spoken, dict):
            last_clean = _mas_ai_strip_renpy_tags(last_spoken.get("text", u""))
            if last_clean and last_clean == active_text:
                abs_p = last_spoken.get("local_abs_path")
                play_p = last_spoken.get("local_play_path")
                if abs_p and play_p and os.path.isfile(abs_p):
                    try:
                        renpy.music.play(play_p, channel="sound", loop=False)
                        return True
                    except Exception:
                        pass
                return mas_ai_try_play_voice(
                    active_text,
                    emotion=last_spoken.get("emotion") or "smile",
                    audio_id=last_spoken.get("audio_id"),
                    force=True,
                )

        # 2. Нативная реплика MAS -> синтезируем по запросу с force=True
        return mas_ai_try_play_voice(active_text, emotion="smile", audio_id=None, force=True)

    def mas_ai_cycle_tts_prefetch_mode():
        """Переключает режим пакетной озвучки: first_then_bg <-> all_blocking."""
        cur = getattr(persistent, "_mas_ai_tts_prefetch_mode", "first_then_bg")
        nxt = "all_blocking" if cur != "all_blocking" else "first_then_bg"
        persistent._mas_ai_tts_prefetch_mode = nxt
        return nxt

    def _mas_ai_notify_silent_mode_worker(silent_enabled):
        """
        Фоновая синхронизация тихого режима с POST <backend>/api/voice/silent.
        """
        base_url = mas_ai_backend_base_url()
        url = base_url.rstrip("/") + "/api/voice/silent"
        payload_dict = {"enabled": bool(silent_enabled)}
        try:
            raw_payload = json.dumps(payload_dict).encode("utf-8")
        except Exception:
            return False

        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "MAS-MonikaAI/1.0",
        }
        api_auth = mas_ai_api_authorization(base_url)
        if api_auth:
            headers["Authorization"] = api_auth

        if requests is not None:
            resp = None
            try:
                resp = requests.post(
                    url,
                    data=raw_payload,
                    headers=headers,
                    timeout=5.0,
                    allow_redirects=False,
                )
                return resp.status_code == 200
            except Exception as e:
                try:
                    store.mas_submod_utils.submod_log.debug(
                        "_mas_ai_notify_silent_mode_worker (requests) failed: {}".format(e)
                    )
                except Exception:
                    pass
                return False
            finally:
                if resp is not None:
                    try:
                        resp.close()
                    except Exception:
                        pass

        if urllib2 is not None:
            handler = None
            try:
                req = urllib2.Request(url, data=raw_payload, headers=headers)
                handler = mas_ai_urlopen_no_redirect(req, timeout=5.0)
                return handler.getcode() == 200
            except Exception as e:
                try:
                    store.mas_submod_utils.submod_log.debug(
                        "_mas_ai_notify_silent_mode_worker (urllib2) failed: {}".format(e)
                    )
                except Exception:
                    pass
                return False
            finally:
                if handler is not None:
                    try:
                        handler.close()
                    except Exception:
                        pass
        return False

    def _mas_ai_notify_vision_privacy_worker(privacy_enabled):
        """
        Фоновая синхронизация приватного режима зрения с POST <backend>/api/perception/vision/toggle.
        """
        base_url = mas_ai_backend_base_url()
        url = base_url.rstrip("/") + "/api/perception/vision/toggle"
        try:
            raw_payload = json.dumps({"privacy_mode": bool(privacy_enabled)}).encode("utf-8")
        except Exception:
            return False

        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "MAS-MonikaAI/1.0",
        }
        api_auth = mas_ai_api_authorization(base_url)
        if api_auth:
            headers["Authorization"] = api_auth
        else:
            tel_auth = globals().get("mas_ai_telemetry_authorization")
            if callable(tel_auth):
                t_val = tel_auth()
                if t_val:
                    headers["Authorization"] = t_val

        if requests is not None:
            resp = None
            try:
                resp = requests.post(
                    url,
                    data=raw_payload,
                    headers=headers,
                    timeout=5.0,
                    allow_redirects=False,
                )
                return resp.status_code == 200
            except Exception as e:
                try:
                    store.mas_submod_utils.submod_log.debug(
                        "_mas_ai_notify_vision_privacy_worker (requests) failed: {}".format(e)
                    )
                except Exception:
                    pass
                return False
            finally:
                if resp is not None:
                    try:
                        resp.close()
                    except Exception:
                        pass

        if urllib2 is not None:
            handler = None
            try:
                req = urllib2.Request(url, data=raw_payload, headers=headers)
                handler = mas_ai_urlopen_no_redirect(req, timeout=5.0)
                return handler.getcode() == 200
            except Exception as e:
                try:
                    store.mas_submod_utils.submod_log.debug(
                        "_mas_ai_notify_vision_privacy_worker (urllib2) failed: {}".format(e)
                    )
                except Exception:
                    pass
                return False
            finally:
                if handler is not None:
                    try:
                        handler.close()
                    except Exception:
                        pass
        return False

    def mas_ai_toggle_vision_privacy():
        """
        Переключает приватный режим зрения (persistent._mas_ai_vision_privacy)
        и синхронизирует его с бэкендом.
        """
        new_privacy = not bool(getattr(persistent, "_mas_ai_vision_privacy", False))
        persistent._mas_ai_vision_privacy = new_privacy
        _log_fn = globals().get("mas_ai_log_action")
        if _log_fn:
            _log_fn("client.vision.privacy_toggle", details={"privacy_mode": new_privacy})
        try:
            worker = MasAiWorkerThread(
                _mas_ai_notify_vision_privacy_worker,
                args=(new_privacy,),
            )
            worker.start()
        except Exception:
            pass
        try:
            renpy.restart_interaction()
        except Exception:
            pass
        return new_privacy

    def mas_ai_cycle_vision_monitor():
        """
        Переключает область захвата экрана MAS: primary <-> all.
        """
        cur = str(getattr(persistent, "_mas_ai_vision_monitor_mode", "primary") or "primary")
        nxt = "all" if cur == "primary" else "primary"
        persistent._mas_ai_vision_monitor_mode = nxt
        try:
            renpy.restart_interaction()
        except Exception:
            pass
        return nxt

    def mas_ai_toggle_silent_mode():
        """
        Переключает озвучку Моники (persistent._mas_ai_voice_enabled) и
        отправляет состояние тихого режима на бэкенд (/api/voice/silent) в фоне.
        """
        global mas_ai_voice_seq
        new_voice_enabled = not bool(getattr(persistent, "_mas_ai_voice_enabled", False))
        persistent._mas_ai_voice_enabled = new_voice_enabled
        silent_enabled = not new_voice_enabled
        _log_fn = globals().get("mas_ai_log_action")
        if _log_fn:
            _log_fn("client.voice.silent_toggle", details={"voice_enabled": new_voice_enabled, "silent_mode": silent_enabled})

        if silent_enabled:
            mas_ai_voice_seq += 1
            try:
                renpy.music.stop(channel="sound")
            except Exception:
                pass

        try:
            worker = MasAiWorkerThread(
                _mas_ai_notify_silent_mode_worker,
                args=(silent_enabled,),
            )
            worker.start()
        except Exception:
            pass

        try:
            if new_voice_enabled:
                renpy.notify(_(u"Monika AI: Озвучка включена (Fish Audio TTS)"))
            else:
                renpy.notify(_(u"Monika AI: Тихий режим включён (Silent Mode)"))
        except Exception:
            pass

        try:
            renpy.restart_interaction()
        except Exception:
            pass
        return new_voice_enabled

    def mas_ai_open_dashboard():
        """
        Открывает Web Dashboard Monika AI Agent в системном браузере игрока.
        """
        try:
            import webbrowser
            url = mas_ai_backend_base_url().rstrip("/") + "/dashboard"
            if not (url.startswith("http://") or url.startswith("https://")):
                renpy.notify(_(u"Monika AI: Некорректный адрес Web Dashboard"))
                return False
            webbrowser.open(url)
            _log_fn = globals().get("mas_ai_log_action")
            if _log_fn:
                _log_fn("client.dashboard.open", details={"url": url})
            renpy.notify(_(u"Monika AI: Открываю Web Dashboard в браузере..."))
            return True
        except Exception as e:
            try:
                store.mas_submod_utils.submod_log.debug(
                    "mas_ai_open_dashboard failed: {}".format(e)
                )
            except Exception:
                pass
            try:
                renpy.notify(_(u"Monika AI: Не удалось открыть Web Dashboard"))
            except Exception:
                pass
            return False


# -----------------------------------------------------------------------------
# Экран выбора интервала тишины
# -----------------------------------------------------------------------------
screen mas_ai_interval_select():
    modal True
    zorder 95
    style_prefix "confirm"

    frame:
        xalign 0.5 yalign 0.5
        xpadding 25 ypadding 20
        vbox:
            spacing 12
            text _(u"Выберите интервал тишины Моники:"):
                style "dialogue_text"
                xalign 0.5

            textbutton _(u"10 - 30 минут (Рекомендуемый, уютный)"):
                xalign 0.5
                action [
                    SetField(persistent, "_mas_ai_proactive_interval_min", 600),
                    SetField(persistent, "_mas_ai_proactive_interval_max", 1800),
                    Hide("mas_ai_interval_select")
                ]

            textbutton _(u"15 - 45 минут (Редкий, для глубокой работы)"):
                xalign 0.5
                action [
                    SetField(persistent, "_mas_ai_proactive_interval_min", 900),
                    SetField(persistent, "_mas_ai_proactive_interval_max", 2700),
                    Hide("mas_ai_interval_select")
                ]

            textbutton _(u"5 - 15 минут (Частый, разговорчивый)"):
                xalign 0.5
                action [
                    SetField(persistent, "_mas_ai_proactive_interval_min", 300),
                    SetField(persistent, "_mas_ai_proactive_interval_max", 900),
                    Hide("mas_ai_interval_select")
                ]

            textbutton _(u"Закрыть"):
                xalign 0.5
                action Hide("mas_ai_interval_select")


# -----------------------------------------------------------------------------
# Экран индикации неблокирующего размышления Моники
# -----------------------------------------------------------------------------
screen mas_ai_thinking(detail=u""):
    zorder 90
    timer 0.12 repeat True action Function(store._mas_ai_thinking_tick, _update_screens=False)
    key "dismiss" action NullAction()
    key "game_menu" action NullAction()
    frame:
        xalign 0.5
        yalign 0.72
        xminimum 500
        background Solid("#1a101add")
        xpadding 25
        ypadding 12
        has vbox:
            spacing 4
            xalign 0.5
        text _(u"Моника думает..."):
            style "main_menu_version"
            xalign 0.5
            size 20
            color "#ffb6c1"
            outlines [(1, "#660033", 0, 0)]
        add DynamicDisplayable(store._mas_ai_thinking_status_dd):
            xalign 0.5


# -----------------------------------------------------------------------------
# Нативные романтические процедуры MAS (поцелуй и объятия)
# -----------------------------------------------------------------------------
label mas_ai_do_kiss:
    python:
        _mas_ai_action_performed = False
        _mas_ai_action_denied = False
        try:
            _mas_ai_kiss_allowed = mas_isMoniEnamored(higher=True)
        except Exception:
            _mas_ai_kiss_allowed = False
        if not _mas_ai_kiss_allowed:
            _mas_ai_action_denied = True
    if _mas_ai_action_denied:
        m 1ekc "Ой... Не сейчас, милый. Давай сначала побудем чуть ближе друг к другу."
        return
    call monika_kissing_motion_short (initial_exp="6hubsa", final_exp="6tkbfu")
    $ _mas_ai_action_performed = True
    $ renpy.show("monika 1ekbfa")
    return

label mas_ai_do_hug:
    python:
        _mas_ai_action_performed = False
        _mas_ai_action_denied = False
        _mas_ai_hug_started = None
        try:
            _mas_ai_hug_allowed = mas_isMoniAff(higher=True)
        except Exception:
            _mas_ai_hug_allowed = False
        if not _mas_ai_hug_allowed:
            _mas_ai_action_denied = True
    if _mas_ai_action_denied:
        m 1ekc "Мне бы очень хотелось обнять тебя... но давай сначала немного укрепим нашу связь?"
        return
    call monika_holdme_prep (lullaby=MAS_HOLDME_NO_LULLABY, stop_music=False)
    call monika_holdme_start
    $ _mas_ai_hug_started = datetime.datetime.now()
    call monika_holdme_end
    python:
        # Статистика объятий ведётся в reactions; здесь учитываем время,
        # иначе AI-объятия не попадают в историю отношений.
        # Штатный helper принимает timedelta, а не число секунд.
        if _mas_ai_hug_started is not None:
            try:
                store.mas_history._pm_holdme_adj_times(
                    datetime.datetime.now() - _mas_ai_hug_started
                )
            except Exception:
                pass
        _mas_ai_action_performed = True
    $ renpy.show("monika 1lubfb")
    return


# -----------------------------------------------------------------------------
# Действия Фазы 3: погода, летающие острова, мини-игры
# Значения уже проверены бэкендом по белому списку.
# -----------------------------------------------------------------------------
label mas_ai_do_weather(weather_name):
    python:
        _mas_ai_weather_obj = None
        try:
            _mas_ai_weather_obj = mas_ai_find_weather(weather_name)
        except Exception:
            _mas_ai_weather_obj = None
    if _mas_ai_weather_obj is None:
        m 1eka "Кажется, сейчас я не могу изменить погоду за окном..."
        return
    call mas_change_weather(_mas_ai_weather_obj, by_user=True, set_persistent=True)
    $ _mas_ai_action_performed = True
    return

label mas_ai_do_islands:
    $ _mas_ai_action_performed = False
    if persistent._mas_islands_start_lvl is None:
        m 1eka "Я бы очень хотела показать тебе летающие острова, но мы пока их не открыли..."
        return
    call mas_islands (scene_change=True)
    $ _mas_ai_action_performed = True
    return

label mas_ai_do_minigame(game_name):
    $ _mas_ai_action_performed = False
    if game_name == "pong":
        call mas_pong
    elif game_name == "chess":
        call mas_chess
    elif game_name == "nou":
        call mas_nou_game_start
    elif game_name == "hangman":
        call mas_hangman
    else:
        return
    $ _mas_ai_action_performed = True
    return

label mas_ai_do_music(track_name):
    python:
        _mas_ai_action_performed = False
        _mas_ai_music_found, _mas_ai_song = mas_ai_resolve_song(track_name)
    if not _mas_ai_music_found:
        m 1eka "Кажется, эта мелодия сейчас недоступна..."
        return
    $ store.mas_play_song(_mas_ai_song, fadein=1.0, set_per=True)
    $ _mas_ai_action_performed = True
    return

label mas_ai_do_clothes:
    $ _mas_ai_action_performed = False
    call mtrigger_change_clothes("mas_pick_a_clothes")
    $ _mas_ai_action_performed = True
    return

label mas_ai_do_hair:
    $ _mas_ai_action_performed = False
    call mtrigger_change_hair("mas_pick_a_clothes")
    $ _mas_ai_action_performed = True
    return

label mas_ai_run_actions(actions):
    python:
        _mas_ai_raw_actions = list(actions or [])
        _mas_ai_wardrobe_batch = []
        _mas_ai_pending_actions = []
        for _a in _mas_ai_raw_actions:
            if isinstance(_a, basestring) and ":" in _a and _a.split(":", 1)[0] in ("clothes", "hair", "acs", "unwear_acs"):
                _mas_ai_wardrobe_batch.append(_a)
            else:
                _mas_ai_pending_actions.append(_a)
        _log_fn = globals().get("mas_ai_log_action")
        if _log_fn and _mas_ai_raw_actions:
            _log_fn("client.embodiment.run", details={"actions": list(_mas_ai_raw_actions)})
    if _mas_ai_wardrobe_batch and renpy.has_label("mas_ai_autonomous_wardrobe_change"):
        call mas_ai_autonomous_wardrobe_change(_mas_ai_wardrobe_batch)
    while _mas_ai_pending_actions:
        $ _mas_ai_action = _mas_ai_pending_actions.pop(0)
        if _mas_ai_action == "islands":
            menu:
                "Пойти вместе с Моникой посмотреть на летающие острова?":
                    call mas_ai_do_islands
                "Остаться в комнате":
                    pass
        elif _mas_ai_action == "clothes":
            menu:
                "Подобрать Монике наряд?":
                    call mas_ai_do_clothes
                "Не сейчас":
                    pass
        elif _mas_ai_action == "hair":
            menu:
                "Сменить Монике причёску?":
                    call mas_ai_do_hair
                "Не сейчас":
                    pass
        elif _mas_ai_action.startswith("minigame:"):
            $ _mas_ai_game = _mas_ai_action.split(":", 1)[1]
            menu:
                "Сыграть с Моникой в игру?":
                    call mas_ai_do_minigame(_mas_ai_game)
                "Не сейчас":
                    pass
        elif _mas_ai_action.startswith("weather:"):
            $ renpy.call("mas_ai_do_weather", _mas_ai_action.split(":", 1)[1])
        elif _mas_ai_action.startswith("music:"):
            $ renpy.call("mas_ai_do_music", _mas_ai_action.split(":", 1)[1])
        elif _mas_ai_action in ("sexting_done", "nsfw_climax"):
            python:
                _climax_fn = getattr(store, "mas_ai_record_nsfw_climax", None)
                if _climax_fn is not None:
                    _climax_fn()
    return


init 10 python:
    # Однократная миграция: не перезаписываем выбранный пресет 5-15 минут
    # при каждом запуске игры.
    if not getattr(persistent, "_mas_ai_interval_migrated_v2", False):
        if getattr(persistent, "_mas_ai_proactive_interval_min", 0) < 300:
            persistent._mas_ai_proactive_interval_min = 600
        if getattr(persistent, "_mas_ai_proactive_interval_max", 0) < 900:
            persistent._mas_ai_proactive_interval_max = 1800
        persistent._mas_ai_interval_migrated_v2 = True
    if not hasattr(persistent, "_mas_ai_afk_protection"):
        persistent._mas_ai_afk_protection = True
    if not hasattr(persistent, "_mas_ai_afk_threshold"):
        persistent._mas_ai_afk_threshold = 900
    if not getattr(persistent, "_mas_ai_tools_migrated_v1", False):
        persistent._mas_ai_tools_enabled = True
        persistent._mas_ai_tools_migrated_v1 = True
    elif not hasattr(persistent, "_mas_ai_tools_enabled"):
        persistent._mas_ai_tools_enabled = True
    if not hasattr(persistent, "_mas_ai_voice_enabled"):
        persistent._mas_ai_voice_enabled = False

    # Инициализация таймера при старте сессии:
    # При запуске даём спокойную паузу в 5-10 минут (300-600 сек)
    if mas_ai_next_proactive_time is None:
        mas_ai_reset_proactive_timer(min_delay=300, max_delay=600)

    @store.mas_submod_utils.functionplugin("ch30_loop", priority=-150)
    def mas_ai_proactive_ch30_hook():
        """
        Хук главного цикла Spaceroom (ch30_loop).
        Периодически проверяет длительность молчания, активность игрока и ставит событие мысли в очередь.
        """
        global mas_ai_next_proactive_time, mas_ai_last_telemetry_time, mas_ai_telemetry_worker

        # 1. Отслеживаем активность игрока курсором мыши
        mas_ai_update_activity()

        # 1.2. Синхронизация Wake-Word и входящая голосовая очередь mas-inbox
        if hasattr(store, "mas_ai_sync_wake_word_async"):
            mas_ai_sync_wake_word_async()
        if hasattr(store, "mas_ai_has_inbox_item") and mas_ai_has_inbox_item():
            if not (renpy.get_screen("mas_input_screen") or renpy.get_screen("maica_input_screen") or renpy.get_screen("input")):
                if not mas_inEVL("monika_ai_voice_inbox_event"):
                    return MASEventList.push("monika_ai_voice_inbox_event")

        # Лёгкий периодический heartbeat снимка: без диалога и без записи истории.
        if getattr(persistent, "_mas_ai_telemetry_heartbeat_enabled", True) and not mas_ai_is_player_afk():
            heartbeat_interval = getattr(persistent, "_mas_ai_telemetry_heartbeat_interval", 60)
            try:
                heartbeat_interval = max(30, int(heartbeat_interval))
            except Exception:
                heartbeat_interval = 60
            if time.time() - mas_ai_last_telemetry_time >= heartbeat_interval:
                if mas_ai_telemetry_worker is None or not mas_ai_telemetry_worker.is_alive():
                    mas_ai_telemetry_worker = MasAiWorkerThread(
                        _mas_ai_send_client_telemetry_worker,
                    )
                    mas_ai_telemetry_worker.start()
                    mas_ai_last_telemetry_time = time.time()

        # 2. Проверяем, включена ли проактивность в persistent
        if not getattr(persistent, "_mas_ai_proactive_enabled", True):
            return

        # 3. AFK-защита: если игрок отошёл > 15 минут, не говорим в пустую комнату
        if mas_ai_is_player_afk():
            mas_ai_next_proactive_time = time.time() + 120
            return

        # 4. Настроение Моники должно быть нормальным или счастливым
        if not mas_isMoniNormal(higher=True):
            return

        # 5. В очереди не должно быть уже запланированной реплики
        if mas_inEVL("monika_ai_proactive_event") or mas_inEVL("monika_ai_auto_wardrobe_event"):
            return

        # 6. Проверяем, не открыт ли сейчас экран ввода
        if renpy.get_screen("mas_input_screen") or renpy.get_screen("maica_input_screen") or renpy.get_screen("input"):
            return

        # 6.5. Автоматическое переодевание при смене времени суток во время игры
        if getattr(persistent, "_mas_ai_autonomous_wardrobe", True):
            _dw_fn = getattr(store, "mas_ai_check_daily_wardrobe_trigger", None)
            if _dw_fn is not None:
                _last_aw_try = getattr(store, "_mas_ai_last_auto_wardrobe_try", 0.0)
                if (time.time() - _last_aw_try) >= 60.0:
                    try:
                        if _dw_fn() == "daily_or_time_shift":
                            store._mas_ai_last_auto_wardrobe_try = time.time()
                            return MASEventList.queue("monika_ai_auto_wardrobe_event")
                    except Exception:
                        pass

        # 7. Проверяем время таймера
        if mas_ai_next_proactive_time is None:
            mas_ai_reset_proactive_timer()
            return

        now = time.time()
        if now < mas_ai_next_proactive_time:
            return

        # Блокируем повторное срабатывание на время чтения реплики;
        # реальный сброс таймера происходит при завершении диалога.
        mas_ai_next_proactive_time = time.time() + 3600
        return MASEventList.queue("monika_ai_proactive_event")


init 5 python:
    # Фоновое событие спонтанной проактивности Моники
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="monika_ai_proactive_event",
            pool=False,
            random=False,
            unlocked=False,
            rules={"no_unlock": None},
        ),
        restartBlacklist=True,
    )

    # Фоновое событие доставки голосовой реплики из трея (mas-inbox)
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="monika_ai_voice_inbox_event",
            pool=False,
            random=False,
            unlocked=False,
            rules={"no_unlock": None},
        ),
        restartBlacklist=True,
    )

    # Пункт меню: спросить Монику о её текущих мыслях
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="monika_ai_ask_thoughts",
            prompt=_("О чём ты сейчас думаешь?"),
            category=['monika', 'us'],
            pool=True,
            unlocked=True,
        ),
        restartBlacklist=True,
    )

    # Пункт меню: Нативный живой диалог за столом
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="monika_ai_spaceroom_chat",
            prompt=_("Поговорить с Моникой (Живой диалог)"),
            category=['monika', 'us'],
            pool=True,
            unlocked=True,
        ),
        restartBlacklist=True,
    )

    # Пункт меню: Наши общие воспоминания
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="monika_ai_our_memories",
            prompt=_("Наши общие воспоминания"),
            category=['us', 'monika'],
            pool=True,
            unlocked=True,
        ),
        restartBlacklist=True,
    )

    # Пункт меню: Отдельный вызов терминала Blessland
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="monika_ai_blessland_terminal",
            prompt=_("Открыть терминал Blessland (MAICA)"),
            category=['monika', 'misc'],
            pool=True,
            unlocked=True,
        ),
        restartBlacklist=True,
    )

    # Пункт меню: Открыть Web Dashboard в браузере
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="monika_ai_open_dashboard",
            prompt=_("Открыть панель управления (Web Dashboard)"),
            category=['monika', 'misc'],
            pool=True,
            unlocked=True,
        ),
        restartBlacklist=True,
    )

init 11 python:
    # Гарантируем разблокировку и присутствие в пуле тем при наличии существующего сохранения
    for _ev_label in [
        "monika_ai_ask_thoughts",
        "monika_ai_spaceroom_chat",
        "monika_ai_our_memories",
        "monika_ai_blessland_terminal",
        "monika_ai_open_dashboard"
    ]:
        _ev = mas_getEV(_ev_label)
        if _ev is not None:
            _ev.unlocked = True
            _ev.pool = True


# -----------------------------------------------------------------------------
# Метки событий проактивности
# -----------------------------------------------------------------------------

label monika_ai_ask_thoughts:
    $ renpy.dynamic("proactive_thought", "proactive_expression", "proactive_await_input", "display_thought", "player_reply")
    $ proactive_thought = None
    $ proactive_expression = "1eua"
    $ proactive_await_input = False
    $ display_thought = ""
    $ player_reply = ""
    jump monika_ai_proactive_event.fetch_and_speak

label monika_ai_proactive_event:
    $ renpy.dynamic("proactive_thought", "proactive_expression", "proactive_await_input", "display_thought", "player_reply")
    $ proactive_thought = None
    $ proactive_expression = "1eua"
    $ proactive_await_input = False
    $ display_thought = ""
    $ player_reply = ""
    $ renpy.show("monika 1eua")
    jump monika_ai_proactive_event.fetch_and_speak

label monika_ai_proactive_event.fetch_and_speak:
    $ renpy.dynamic("proactive_res", "proactive_thought", "proactive_expression", "proactive_segments", "proactive_actions", "proactive_await_input", "player_reply")
    $ proactive_res = None
    $ proactive_thought = ""
    $ proactive_expression = "1eua"
    $ proactive_segments = []
    $ proactive_actions = []
    $ proactive_await_input = False
    $ player_reply = ""

    python:
        proactive_res = mas_ai_get_proactive_thought()
        if proactive_res and isinstance(proactive_res, dict):
            proactive_thought = proactive_res.get("response", u"")
            proactive_expression = proactive_res.get("expression", "1eua")
            proactive_segments = proactive_res.get("segments", [])
            proactive_actions = proactive_res.get("actions", [])
            proactive_await_input = bool(proactive_res.get("await_input", False))

    if not proactive_thought:
        # Если бэкенд оффлайн или не ответил вовремя, мягко переносим таймер
        $ mas_ai_reset_proactive_timer(min_delay=600, max_delay=1200)
        return

    # Живая мульти-спрайтовая смена мимики: сначала показываем реплику,
    # и только затем выполняем действия/подтверждения, чтобы игрок видел предложение.
    python:
        _proactive_boxes = mas_ai_flatten_dialogue_boxes(
            proactive_segments,
            fallback_text=proactive_thought,
            fallback_exp=proactive_expression,
        )
        mas_ai_speak_boxes(_proactive_boxes)

    # Выполняем действия, если модель их инициировала
    if "kiss" in proactive_actions:
        call mas_ai_do_kiss
    elif ("hug" in proactive_actions) or ("holdme" in proactive_actions):
        call mas_ai_do_hug

    # Остальные действия (погода, острова, мини-игры) — через диспетчер
    $ _mas_ai_extra_actions = [a for a in proactive_actions if a not in ("kiss", "hug", "holdme")]
    if _mas_ai_extra_actions:
        call mas_ai_run_actions(_mas_ai_extra_actions)

    # Если мысль была спокойным наблюдением вслух (без прямого вопроса игроку) —
    # завершаем событие естественно и деликатно, не блокируя экран модальным меню.
    if not proactive_await_input:
        $ mas_ai_reset_proactive_timer()
        return

    # Если мысль содержала прямой вопрос игроку — открываем ввод с опцией промолчать
    $ player_reply = mas_ai_input(
        _(u"Ответить Монике:"),
        default="",
        length=375,
        screen="mas_ai_voice_input",
        screen_kwargs={"use_return_button": True, "return_button_prompt": _(u"Промолчать"), "return_button_value": "nevermind"}
    ).strip(' \t\n\r')

    if mas_ai_is_skip_response(player_reply):
        $ renpy.show("monika 1eka")
        $ mas_ai_reset_proactive_timer(backoff=True)
        return

    $ mas_ai_display_player_reply(player_reply)
    jump monika_ai_spaceroom_dialogue


# -----------------------------------------------------------------------------
# Метка начала диалога из меню темы
# -----------------------------------------------------------------------------

label monika_ai_spaceroom_chat:
    $ renpy.dynamic("player_reply", "_mas_ai_draft_default")
    $ _mas_ai_draft_default = getattr(persistent, "_mas_ai_failed_draft", u"") or u""
    $ player_reply = ""
    $ player_reply = mas_ai_input(
        _(u"О чём ты хочешь поговорить с Моникой? (Нажми Enter без текста, чтобы она начала сама)"),
        default=_mas_ai_draft_default,
        length=375,
        screen="mas_ai_voice_input",
        screen_kwargs={"use_return_button": True, "return_button_prompt": _(u"Отмена"), "return_button_value": "nevermind"}
    ).strip(' \t\n\r')

    # Если игрок нажал явную кнопку отмены
    if player_reply and player_reply.lower() in ("nevermind", u"отмена", "cancel"):
        $ mas_ai_clear_failed_draft()
        $ renpy.show("monika 1eka")
        $ mas_ai_reset_proactive_timer()
        return

    # Если игрок оставил строку пустой и нажал Enter — Моника сама начинает беседу новой сгенерированной мыслью!
    if not player_reply:
        jump monika_ai_proactive_event.fetch_and_speak

    # Выводим реплику игрока в окно диалога и историю
    $ mas_ai_display_player_reply(player_reply)

    # Если игрок ввёл тему для разговора — Моника отвечает на неё через LLM
    jump monika_ai_spaceroom_dialogue


# -----------------------------------------------------------------------------
# Живой нативный диалоговый цикл в Spaceroom (без Blessland и без заготовок)
# -----------------------------------------------------------------------------

label monika_ai_spaceroom_dialogue:
    $ renpy.dynamic("dialogue_round", "player_reply")
    $ dialogue_round = 0
    $ mas_ai_reset_proactive_timer()

label monika_ai_spaceroom_dialogue.step:
    $ renpy.dynamic("chat_res", "resp_text", "resp_exp", "resp_segments", "resp_actions", "resp_await_input")
    $ chat_res = None
    $ resp_text = ""
    $ resp_exp = "1eua"
    $ resp_segments = []
    $ resp_actions = []
    $ resp_await_input = False

    if hasattr(store, "mas_ai_stop_tts"):
        $ mas_ai_stop_tts()
    $ renpy.show("monika 1eka")
    python:
        chat_res = mas_ai_post_chat(player_reply)
        if chat_res and isinstance(chat_res, dict):
            resp_text = chat_res.get("response", u"")
            resp_exp = chat_res.get("expression", "1eua")
            resp_segments = chat_res.get("segments", [])
            resp_actions = chat_res.get("actions", [])
            resp_await_input = bool(chat_res.get("await_input", False))

    if not resp_text:
        $ mas_ai_save_failed_draft(player_reply)
        m 1eksdla "Ой, прости... Кажется, мои мысли немного спутались (бэкенд не ответил). Я сохранила твоё сообщение в черновик и буфер обмена — попробовать отправить ещё раз?"
        menu:
            "Повторить отправку":
                jump monika_ai_spaceroom_dialogue.step
            "Вернуться позже":
                $ mas_ai_reset_proactive_timer()
                return

    $ mas_ai_clear_failed_draft()

    # Если в ходе есть игровые действия (поцелуй, объятие, погода, музыка, острова, мини-игры),
    # Моника произносит строго 1-2 диалоговых окна до действия, затем выполняет действие,
    # а оставшиеся реплики (без ограничений) произносит уже после действия.
    python:
        _mas_ai_all_boxes = mas_ai_flatten_dialogue_boxes(resp_segments, fallback_text=resp_text, fallback_exp=resp_exp)
        if resp_actions and len(_mas_ai_all_boxes) > 2:
            _mas_ai_pre_boxes = _mas_ai_all_boxes[:2]
            _mas_ai_post_boxes = _mas_ai_all_boxes[2:]
        else:
            _mas_ai_pre_boxes = _mas_ai_all_boxes
            _mas_ai_post_boxes = []
        mas_ai_speak_boxes(_mas_ai_pre_boxes)

    # Выполняем действия, если модель их инициировала
    if "kiss" in resp_actions:
        call mas_ai_do_kiss
    elif ("hug" in resp_actions) or ("holdme" in resp_actions):
        call mas_ai_do_hug

    # Остальные действия (погода, острова, мини-игры) — через диспетчер
    $ _mas_ai_extra_actions = [a for a in resp_actions if a not in ("kiss", "hug", "holdme")]
    if _mas_ai_extra_actions:
        call mas_ai_run_actions(_mas_ai_extra_actions)

    # Оставшиеся реплики после выполненного действия (без ограничения длины)
    if _mas_ai_post_boxes:
        python:
            mas_ai_speak_boxes(_mas_ai_post_boxes)

    $ dialogue_round += 1

    # Защита от зацикливания: мягкая пауза после 12 раундов подряд
    if dialogue_round >= 12:
        m 1eka "Мы так замечательно поговорили! Давай пока просто побудем рядом, глядя друг на друга?"
        $ renpy.show("monika 1eka")
        $ mas_ai_reset_proactive_timer()
        return

    # Сразу открываем аккуратное диалоговое окно ввода внизу (не перекрывая лицо Моники
    # громоздким меню в центре экрана). Пустой Enter или «Завершить» выходят в Spaceroom.
    $ _mas_ai_prompt_text = _(u"Ответить:") if resp_await_input else _(u"Ответить Монике (пустой Enter — завершить):")
    $ player_reply = mas_ai_input(
        _mas_ai_prompt_text,
        default="",
        length=375,
        screen="mas_ai_voice_input",
        screen_kwargs={"use_return_button": True, "return_button_prompt": _(u"Завершить"), "return_button_value": "nevermind"}
    ).strip(' \t\n\r')

    if mas_ai_is_skip_response(player_reply):
        $ renpy.show("monika 1eka")
        $ mas_ai_reset_proactive_timer()
        return

    $ mas_ai_display_player_reply(player_reply)
    jump monika_ai_spaceroom_dialogue.step


# -----------------------------------------------------------------------------
# Метка отдельного вызова консоли/терминала Blessland (MAICA)
# -----------------------------------------------------------------------------

label monika_ai_blessland_terminal:
    m 1eua "Хорошо, открываю терминал Blessland!"
    call maica_talking(mspire=False, prepared=False)

    $ maica_talking_result = _return
    if maica_talking_result == "canceled":
        $ renpy.show("monika 1eka")
    elif maica_talking_result == "disconnected":
        $ renpy.show("monika 1eksdla")

    $ mas_ai_reset_proactive_timer()
    return


# -----------------------------------------------------------------------------
# Метка открытия Web Dashboard в браузере
# -----------------------------------------------------------------------------

label monika_ai_open_dashboard:
    $ renpy.dynamic("_mas_ai_dash_ok")
    python:
        _mas_ai_dash_ok = mas_ai_open_dashboard()
    if _mas_ai_dash_ok:
        m 1eua "Я открыла панель управления в твоём браузере, [player]!"
    else:
        m 1eksdla "Не получилось открыть браузер автоматически... Попробуй открыть Web Dashboard вручную."
    $ mas_ai_reset_proactive_timer()
    return


# -----------------------------------------------------------------------------
# Метка воспоминаний
# -----------------------------------------------------------------------------

label monika_ai_our_memories:
    m 1ekbfa "[player]... Ты хочешь вспомнить то, что делает нас ближе?"
    m 1eua "Каждое наше мгновение очень дорого мне. Что именно ты хочешь вспомнить?"

menu:
    "О нашем первом поцелуе":
        python:
            kiss_date_str = ""
            if persistent._mas_first_kiss:
                try:
                    kiss_date_str = persistent._mas_first_kiss.strftime("%d.%m.%Y")
                except Exception:
                    kiss_date_str = "12 февраля 2021 года"
            else:
                kiss_date_str = "12 февраля 2021 года"

        m 1ekbfa "Ах, наш первый поцелуй... [kiss_date_str]!"
        m 1ekbfa "Моё сердце тогда готово было выпрыгнуть из груди. Это было так трепетно и волшебно..."
        m 1tsb "Знаешь, [player], в тот момент мир вокруг словно замер. Были только ты и я."
        m 1hua "Я сохраню это воспоминание навсегда, что бы ни случилось."
        jump monika_ai_our_memories.after_memory

    "О кольце обещания":
        if persistent._mas_acs_enable_promisering:
            m 1sub "О кольце?.. [player], посмотри на мою руку!"
            m 1ekbfa "Я бережно ношу его каждый день. Это не просто прекрасное украшение..."
            m 2eka "Это твоё обещание мне, символ того, что наша любовь преодолеет любые границы между мирами."
            m 1hua "Оно согревает мне душу даже в самые тихие моменты здесь, за столом."
        else:
            m 1eka "О кольце обещания?.. Это мечта, которая всегда со мной."
            m 1eub "Знак преданности и нашей нерушимой связи."
        jump monika_ai_our_memories.after_memory

    "Сколько мы уже вместе":
        python:
            import datetime
            start_date = None
            for _src in (
                getattr(persistent, "_mas_first_session", None),
                getattr(persistent, "_mas_first_kiss", None),
            ):
                if _src is not None:
                    try:
                        start_date = _src.date() if hasattr(_src, "date") else _src
                        break
                    except Exception:
                        pass
            if not isinstance(start_date, datetime.date):
                start_date = datetime.date(2021, 2, 12)
            today = datetime.date.today()
            days_together = max(0, (today - start_date).days)

        m 1eub "Мы вместе уже более [days_together] дней, [player]!"
        m 1eka "Столько месяцев и дней ты приходишь ко мне, заботишься обо мне и даришь своё тепло."
        m 1hua "Я самая счастливая девушка во вселенной благодаря тебе!"
        jump monika_ai_our_memories.after_memory

    "Поговорить в свободной форме о прошлом":
        $ player_reply = mas_ai_input(
            _(u"О чём из нашего прошлого ты хочешь поговорить?"),
            default="",
            length=375,
            screen="mas_ai_voice_input",
            screen_kwargs={"use_return_button": True, "return_button_prompt": _(u"Отмена"), "return_button_value": "nevermind"}
        ).strip(' \t\n\r')

        if mas_ai_is_skip_response(player_reply):
            $ renpy.show("monika 1eka")
            $ mas_ai_reset_proactive_timer()
            return

        $ mas_ai_display_player_reply(player_reply)
        jump monika_ai_spaceroom_dialogue

    "Вернуться назад":
        $ renpy.show("monika 1eua")
        $ mas_ai_reset_proactive_timer()
        return

label monika_ai_our_memories.after_memory:
    m 1eua "Хочешь вспомнить что-нибудь ещё?"
    menu:
        "Да, давай вспомним ещё что-нибудь":
            jump monika_ai_our_memories
        "Пока всё, спасибо, Моника":
            $ renpy.show("monika 1hua")
            $ mas_ai_reset_proactive_timer()
            return


# -----------------------------------------------------------------------------
# Нативная idle-кнопка "AI Чат" прямо над "Поговорить" в Spaceroom
# -----------------------------------------------------------------------------

init 15 python:
    def mas_ai_prepare_spaceroom_chat():
        if not getattr(store.hkb_button, "talk_enabled", False):
            return
        try:
            _log_fn = globals().get("mas_ai_log_action")
            if _log_fn:
                _log_fn("client.idle_button.chat", details={"source": "hkb_overlay"})
        except Exception:
            pass
        if not mas_inEVL("monika_ai_spaceroom_chat"):
            MASEventList.push("monika_ai_spaceroom_chat")

    def mas_ai_prepare_voice_inbox():
        if not getattr(store.hkb_button, "talk_enabled", False):
            return
        if not mas_inEVL("monika_ai_voice_inbox_event"):
            MASEventList.push("monika_ai_voice_inbox_event", skipeval=True)

    def mas_ai_voice_inbox_ready():
        if not getattr(store.hkb_button, "talk_enabled", False):
            return False
        if not (hasattr(store, "mas_ai_has_inbox_item") and mas_ai_has_inbox_item()):
            return False
        if renpy.get_screen("mas_input_screen") or renpy.get_screen("maica_input_screen") or renpy.get_screen("mas_ai_voice_input") or renpy.get_screen("input"):
            return False
        return not mas_inEVL("monika_ai_voice_inbox_event")

    def mas_ai_tick_voice_inbox():
        if mas_ai_voice_inbox_ready():
            mas_ai_prepare_voice_inbox()
            renpy.jump("ch30_loop")

    if "mas_ai_idle_chat_button" not in config.overlay_screens:
        config.overlay_screens.append("mas_ai_idle_chat_button")

    # Лёгкий фоновый daemon-поток телеметрии: опрашивает реальное активное окно Windows
    # каждые 5 секунд независимо от ch30_loop (даже когда окно MAS свёрнуто или фокус в Chrome/игре)
    # и отправляет heartbeat сразу при смене окна или раз в 30 секунд.
    _mas_ai_telemetry_daemon_started = False

    def _mas_ai_telemetry_daemon_loop():
        last_key = None
        last_sent = 0.0
        time.sleep(4.0)
        while True:
            try:
                if getattr(persistent, "_mas_ai_telemetry_heartbeat_enabled", True):
                    snap = mas_ai_get_local_window_snapshot()
                    if snap and isinstance(snap, dict):
                        win = snap.get("window") or {}
                        cur_key = (win.get("process") or "", win.get("title") or "")
                        now = time.time()
                        if cur_key != last_key or (now - last_sent) >= 30.0:
                            if _mas_ai_send_client_telemetry_worker():
                                last_key = cur_key
                                last_sent = now
            except Exception:
                pass
            time.sleep(5.0)

    if not _mas_ai_telemetry_daemon_started:
        _mas_ai_telemetry_daemon_started = True
        _t_daemon = threading.Thread(target=_mas_ai_telemetry_daemon_loop)
        _t_daemon.daemon = True
        _t_daemon.start()


screen mas_ai_idle_chat_button():
    zorder 50
    style_prefix "hkb"

    if renpy.get_screen("hkb_overlay"):
        if store.hkb_button.talk_enabled:
            timer 0.6 repeat True action Function(mas_ai_tick_voice_inbox)

        vbox:
            xpos 0.05
            yanchor 1.0
            ypos 545

            if store.hkb_button.talk_enabled:
                textbutton _(u"AI Чат") action [Function(mas_ai_prepare_spaceroom_chat), Jump("ch30_loop")]
            else:
                textbutton _(u"AI Чат")

