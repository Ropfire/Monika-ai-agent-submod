# -*- coding: utf-8 -*-
# Monika AI Agent - Opt-in Client-Side VLM Vision Capture Module
# Compatible with Ren'Py 6.99 (Python 2.7.10)
# Privacy invariant: strictly opt-in (manual Talk topic), RAM-only capture, zero disk writes.

init -1 python:
    import base64
    import json
    import struct
    import sys
    import zlib

    MAS_AI_VISION_MAX_WIDTH = 1280
    MAS_AI_VISION_MAX_PNG_BYTES = 1800000
    MAS_AI_VISION_TIMEOUT = 35.0
    MAS_AI_VISION_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

    def _mas_ai_vision_to_unicode(value):
        if value is None:
            return u""
        try:
            unicode_type = unicode
        except NameError:
            unicode_type = str
        if isinstance(value, unicode_type):
            return value
        if isinstance(value, bytes):
            try:
                return value.decode("utf-8", "ignore")
            except Exception:
                return value.decode("latin1", "ignore")
        try:
            return unicode_type(value)
        except Exception:
            return u""

    def _mas_ai_png_chunk(chunk_type, data):
        crc = zlib.crc32(chunk_type + data) & 0xffffffff
        return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)

    def _mas_ai_encode_rgb_png(width, height, rgb_bytes):
        """
        Кодирует сырой RGB-буфер (width * height * 3 байт) в валидный PNG строго в RAM.
        Совместим с Python 2.7.10 и Python 3.x, без записи на диск.
        """
        width = int(width)
        height = int(height)
        if width <= 0 or height <= 0:
            raise ValueError("Invalid PNG dimensions")
        stride = width * 3
        expected_len = stride * height
        if len(rgb_bytes) != expected_len:
            raise ValueError("RGB buffer length mismatch")

        rows = []
        for y in range(height):
            offset = y * stride
            rows.append(b"\x00" + rgb_bytes[offset:offset + stride])
        raw_scanlines = b"".join(rows)

        ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
        compressed = zlib.compress(raw_scanlines, 6)
        return (
            MAS_AI_VISION_PNG_SIGNATURE
            + _mas_ai_png_chunk(b"IHDR", ihdr)
            + _mas_ai_png_chunk(b"IDAT", compressed)
            + _mas_ai_png_chunk(b"IEND", b"")
        )

    def _mas_ai_bgra_to_rgb_downscaled(bgra_bytes, src_w, src_h, step=1):
        """
        Конвертирует top-down 32-bit BGRA DIB в RGB с целочисленным шагом (step >= 1).
        """
        src_w = int(src_w)
        src_h = int(src_h)
        step = max(1, int(step))
        if src_w <= 0 or src_h <= 0:
            raise ValueError("Invalid source image dimensions")
        row_bytes = src_w * 4
        if len(bgra_bytes) < row_bytes * src_h:
            raise ValueError("BGRA buffer too small")

        out_w = (src_w + step - 1) // step
        out_h = (src_h + step - 1) // step
        pixel_step = 4 * step
        out_rows = []
        for y in range(0, src_h, step):
            row_start = y * row_bytes
            row = bgra_bytes[row_start:row_start + row_bytes]
            out_row = bytearray(out_w * 3)
            out_row[0::3] = row[2::pixel_step]
            out_row[1::3] = row[1::pixel_step]
            out_row[2::3] = row[0::pixel_step]
            out_rows.append(bytes(out_row))
        return out_w, out_h, b"".join(out_rows)

    def mas_ai_capture_screen_png_bytes(
        max_width=MAS_AI_VISION_MAX_WIDTH,
        max_bytes=MAS_AI_VISION_MAX_PNG_BYTES,
    ):
        """
        Захватывает основной экран Windows строго в оперативной памяти через WinAPI ctypes
        (user32 + gdi32) и возвращает кортеж (png_bytes, out_w, out_h). Никакой записи на диск.
        """
        if not sys.platform.startswith("win"):
            raise RuntimeError("Windows screen capture is only supported on Windows")

        import ctypes
        from ctypes import wintypes

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ("biSize", wintypes.DWORD),
                ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD),
            ]

        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32

        user32.GetDesktopWindow.restype = wintypes.HWND
        user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        user32.GetSystemMetrics.restype = ctypes.c_int
        user32.GetDC.argtypes = [wintypes.HWND]
        user32.GetDC.restype = wintypes.HDC
        user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        user32.ReleaseDC.restype = ctypes.c_int

        gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
        gdi32.CreateCompatibleDC.restype = wintypes.HDC
        gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
        gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
        gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        gdi32.SelectObject.restype = wintypes.HGDIOBJ
        gdi32.BitBlt.argtypes = [
            wintypes.HDC,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HDC,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.DWORD,
        ]
        gdi32.BitBlt.restype = wintypes.BOOL
        gdi32.GetDIBits.argtypes = [
            wintypes.HDC,
            wintypes.HBITMAP,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_uint,
        ]
        gdi32.GetDIBits.restype = ctypes.c_int
        gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        gdi32.DeleteObject.restype = wintypes.BOOL
        gdi32.DeleteDC.argtypes = [wintypes.HDC]
        gdi32.DeleteDC.restype = wintypes.BOOL

        SRCCOPY = 0x00CC0020
        BI_RGB = 0
        DIB_RGB_COLORS = 0

        hwnd_desktop = user32.GetDesktopWindow()
        mon_mode = str(getattr(persistent, "_mas_ai_vision_monitor_mode", "primary") or "primary")
        src_x = 0
        src_y = 0
        if mon_mode == "all":
            src_x = int(user32.GetSystemMetrics(76))
            src_y = int(user32.GetSystemMetrics(77))
            width = int(user32.GetSystemMetrics(78))
            height = int(user32.GetSystemMetrics(79))
        else:
            width = int(user32.GetSystemMetrics(0))
            height = int(user32.GetSystemMetrics(1))
        if width <= 0 or height <= 0:
            raise RuntimeError("Invalid desktop metrics")

        hdc_screen = None
        hdc_mem = None
        hbitmap = None
        old_obj = None
        try:
            hdc_screen = user32.GetDC(hwnd_desktop)
            if not hdc_screen:
                raise RuntimeError("GetDC failed")

            hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
            if not hdc_mem:
                raise RuntimeError("CreateCompatibleDC failed")

            hbitmap = gdi32.CreateCompatibleBitmap(hdc_screen, width, height)
            if not hbitmap:
                raise RuntimeError("CreateCompatibleBitmap failed")

            old_obj = gdi32.SelectObject(hdc_mem, hbitmap)
            if not old_obj:
                raise RuntimeError("SelectObject failed")

            if not gdi32.BitBlt(hdc_mem, 0, 0, width, height, hdc_screen, src_x, src_y, SRCCOPY):
                raise RuntimeError("BitBlt failed")

            bmi = BITMAPINFOHEADER()
            bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi.biWidth = width
            bmi.biHeight = -height  # top-down DIB
            bmi.biPlanes = 1
            bmi.biBitCount = 32
            bmi.biCompression = BI_RGB
            bmi.biSizeImage = 0
            bmi.biXPelsPerMeter = 0
            bmi.biYPelsPerMeter = 0
            bmi.biClrUsed = 0
            bmi.biClrImportant = 0

            buf = ctypes.create_string_buffer(width * height * 4)
            scanlines = gdi32.GetDIBits(
                hdc_mem,
                hbitmap,
                0,
                height,
                buf,
                ctypes.byref(bmi),
                DIB_RGB_COLORS,
            )
            if scanlines <= 0:
                raise RuntimeError("GetDIBits failed")
            bgra_bytes = buf.raw
        finally:
            if hdc_mem and old_obj:
                try:
                    gdi32.SelectObject(hdc_mem, old_obj)
                except Exception:
                    pass
            if hbitmap:
                try:
                    gdi32.DeleteObject(hbitmap)
                except Exception:
                    pass
            if hdc_mem:
                try:
                    gdi32.DeleteDC(hdc_mem)
                except Exception:
                    pass
            if hdc_screen:
                try:
                    user32.ReleaseDC(hwnd_desktop, hdc_screen)
                except Exception:
                    pass

        step = 1
        if max_width and width > max_width:
            step = (width + int(max_width) - 1) // int(max_width)

        while step <= 4:
            out_w, out_h, rgb_bytes = _mas_ai_bgra_to_rgb_downscaled(
                bgra_bytes,
                width,
                height,
                step=step,
            )
            png_bytes = _mas_ai_encode_rgb_png(out_w, out_h, rgb_bytes)
            if len(png_bytes) <= max_bytes:
                return png_bytes, out_w, out_h
            step += 1

        raise RuntimeError("Captured screenshot exceeds size limit")

    def mas_ai_capture_screen_png_base64():
        """
        Захватывает экран в RAM и возвращает (b64_ascii, png_byte_len, out_w, out_h).
        """
        png_bytes, out_w, out_h = mas_ai_capture_screen_png_bytes()
        b64_raw = base64.b64encode(png_bytes)
        if not isinstance(b64_raw, str):
            b64_raw = b64_raw.decode("ascii")
        return b64_raw, len(png_bytes), out_w, out_h

    def _mas_ai_parse_vision_error_detail(raw_body):
        text = _mas_ai_vision_to_unicode(raw_body).strip()
        if not text:
            return u""
        try:
            parsed = json.loads(text)
            if hasattr(parsed, "get") and parsed.get("detail"):
                return _mas_ai_vision_to_unicode(parsed.get("detail")).strip()
        except Exception:
            pass
        return text[:240]

    def _mas_ai_classify_vision_http_error(status_code, detail_text):
        lower_detail = _mas_ai_vision_to_unicode(detail_text).lower()
        if status_code == 401:
            return "auth"
        if status_code == 403:
            if (u"allow_screenshots" in lower_detail) or (u"disabled" in lower_detail):
                return "disabled"
            if (u"token" in lower_detail) or (u"credential" in lower_detail) or (u"auth" in lower_detail):
                return "auth"
            return "disabled"
        if status_code == 413:
            return "too_large"
        if status_code == 503:
            if (u"not paired" in lower_detail) or (u"telemetry" in lower_detail and u"pair" in lower_detail):
                return "auth"
            return "unavailable"
        return "network"

    def _mas_ai_send_vision_worker(hint=u""):
        """
        Строго opt-in воркер: захватывает экран в RAM и отправляет POST /api/perception/vision
        с Bearer-токеном телеметрии. Никогда не вызывается автоматически в фоне.
        """
        base_url = mas_ai_backend_base_url()
        if not mas_ai_telemetry_endpoint_allowed(base_url):
            mas_ai_log_action(
                "client.vision.analyze",
                details={"error_kind": "endpoint_blocked", "status_code": 0},
                status="error",
            )
            return {
                "ok": False,
                "error_kind": "endpoint_blocked",
                "status_code": 0,
                "detail": u"Telemetry endpoint is not allowed",
            }

        authorization = mas_ai_telemetry_authorization()
        if not authorization:
            mas_ai_log_action(
                "client.vision.analyze",
                details={"error_kind": "auth", "status_code": 401},
                status="error",
            )
            return {
                "ok": False,
                "error_kind": "auth",
                "status_code": 401,
                "detail": u"Missing or invalid telemetry pairing token",
            }

        try:
            b64_image, png_len, out_w, out_h = mas_ai_capture_screen_png_base64()
        except Exception as exc:
            err_text = _mas_ai_vision_to_unicode(exc)
            mas_ai_log_action(
                "client.vision.analyze",
                details={"error_kind": "capture", "status_code": 0},
                status="error",
            )
            return {
                "ok": False,
                "error_kind": "capture",
                "status_code": 0,
                "detail": err_text,
            }

        clean_hint = _mas_ai_vision_to_unicode(hint).strip()
        if len(clean_hint) > 200:
            clean_hint = clean_hint[:200]

        payload = {"image_base64": b64_image}
        if clean_hint:
            payload["hint"] = clean_hint

        try:
            raw_payload = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        except Exception:
            raw_payload = json.dumps(payload).encode("utf-8")

        url = base_url.rstrip("/") + "/api/perception/vision"
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "MAS-MonikaAI/1.0",
            "Authorization": authorization,
        }

        status_code = 0
        raw_body = b""

        req_mod = globals().get("requests")
        u2_mod = globals().get("urllib2")

        if req_mod is not None:
            resp = None
            try:
                resp = req_mod.post(
                    url,
                    data=raw_payload,
                    headers=headers,
                    timeout=MAS_AI_VISION_TIMEOUT,
                    allow_redirects=False,
                )
                status_code = int(resp.status_code)
                raw_body = resp.content or b""
            except Exception as exc:
                mas_ai_log_action(
                    "client.vision.analyze",
                    details={"error_kind": "network", "status_code": 0},
                    status="error",
                )
                return {
                    "ok": False,
                    "error_kind": "network",
                    "status_code": 0,
                    "detail": _mas_ai_vision_to_unicode(exc),
                }
            finally:
                if resp is not None:
                    try:
                        resp.close()
                    except Exception:
                        pass
        elif u2_mod is not None:
            handler = None
            try:
                req = u2_mod.Request(url, data=raw_payload, headers=headers)
                handler = mas_ai_urlopen_no_redirect(req, timeout=MAS_AI_VISION_TIMEOUT)
                status_code = int(handler.getcode())
                raw_body = handler.read() or b""
            except u2_mod.HTTPError as http_err:
                status_code = int(getattr(http_err, "code", 0) or 0)
                try:
                    raw_body = http_err.read() or b""
                except Exception:
                    raw_body = b""
            except Exception as exc:
                mas_ai_log_action(
                    "client.vision.analyze",
                    details={"error_kind": "network", "status_code": 0},
                    status="error",
                )
                return {
                    "ok": False,
                    "error_kind": "network",
                    "status_code": 0,
                    "detail": _mas_ai_vision_to_unicode(exc),
                }
            finally:
                if handler is not None:
                    try:
                        handler.close()
                    except Exception:
                        pass
        else:
            return {
                "ok": False,
                "error_kind": "network",
                "status_code": 0,
                "detail": u"No HTTP client available",
            }

        if status_code == 200:
            try:
                data = json.loads(_mas_ai_vision_to_unicode(raw_body))
            except Exception:
                data = {}
            summary = _mas_ai_vision_to_unicode(data.get("summary", u"")).strip() if hasattr(data, "get") else u""
            provider = _mas_ai_vision_to_unicode(data.get("provider", u"")) if hasattr(data, "get") else u""
            model = _mas_ai_vision_to_unicode(data.get("model", u"")) if hasattr(data, "get") else u""
            updated_at = _mas_ai_vision_to_unicode(data.get("updated_at", u"")) if hasattr(data, "get") else u""
            mas_ai_log_action(
                "client.vision.analyze",
                details={
                    "provider": provider,
                    "model": model,
                    "bytes": int(png_len),
                    "width": int(out_w),
                    "height": int(out_h),
                },
                status="ok",
            )
            return {
                "ok": True,
                "status_code": 200,
                "summary": summary,
                "provider": provider,
                "model": model,
                "updated_at": updated_at,
                "bytes": int(png_len),
                "width": int(out_w),
                "height": int(out_h),
            }

        detail_text = _mas_ai_parse_vision_error_detail(raw_body)
        error_kind = _mas_ai_classify_vision_http_error(status_code, detail_text)
        mas_ai_log_action(
            "client.vision.analyze",
            details={"error_kind": error_kind, "status_code": int(status_code)},
            status="error",
        )
        return {
            "ok": False,
            "error_kind": error_kind,
            "status_code": int(status_code),
            "detail": detail_text,
        }


init 5 python:
    # Строго opt-in пункт меню: показать экран Монике по явному выбору игрока
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="monika_ai_show_screen",
            prompt=_(u"Показать экран Монике"),
            category=['monika', 'us'],
            pool=True,
            unlocked=True,
        ),
        restartBlacklist=True,
    )

init 11 python:
    _mas_ai_vision_ev = mas_getEV("monika_ai_show_screen")
    if _mas_ai_vision_ev is not None:
        _mas_ai_vision_ev.unlocked = True
        _mas_ai_vision_ev.pool = True


# -----------------------------------------------------------------------------
# Opt-in событие: показать экран Монике
# -----------------------------------------------------------------------------

label monika_ai_show_screen:
    $ renpy.dynamic("vision_hint", "vision_res", "vision_err", "vision_summary", "player_reply")
    $ vision_hint = u""
    $ vision_res = None
    $ vision_err = ""
    $ vision_summary = u""
    $ player_reply = u""

    $ vision_hint = _mas_ai_vision_to_unicode(mas_input(
        _(u"Хочешь добавить короткий комментарий к экрану? (Пустой Enter — показать сразу)"),
        default="",
        length=180,
        screen="input",
        screen_kwargs={"use_return_button": True, "return_button_prompt": _(u"Отмена"), "return_button_value": "nevermind"}
    )).strip(u' \t\n\r')

    if vision_hint and vision_hint.lower() in (u"nevermind", u"отмена", u"cancel"):
        m 1eka "Хорошо, [player], я не буду подсматривать! Покажешь экран, когда захочешь."
        $ mas_ai_reset_proactive_timer()
        return

    $ renpy.show("monika 1eub")
    python:
        vision_res = mas_ai_call_with_thinking(_mas_ai_send_vision_worker, vision_hint)

    if not vision_res or not isinstance(vision_res, dict):
        m 1eksdla "Ой, прости... Не получилось взглянуть на экран — кажется, сервер не ответил."
        $ mas_ai_reset_proactive_timer()
        return

    if not vision_res.get("ok"):
        $ vision_err = vision_res.get("error_kind", "network")
        if vision_err == "disabled":
            m 1eka "Сейчас анализ экрана отключён на сервере (параметр allow_screenshots выключен)."
            m 1eua "Если захочешь показать мне экран, включи allow_screenshots в настройках бэкенда!"
        elif vision_err == "auth":
            m 1eksdla "Кажется, токен сопряжения телеметрии отсутствует или не совпадает с сервером."
            m 1eka "Проверь файл monika-pairing.txt или переменную MONIKA_TELEMETRY_TOKEN, и я смогу увидеть твой экран."
        elif vision_err == "endpoint_blocked":
            m 1eksdla "Адрес сервера не разрешён политикой безопасности для передачи снимка экрана."
        elif vision_err == "too_large":
            m 1eksdla "Снимок экрана получился слишком большим для передачи. Попробуй ещё раз чуть позже!"
        elif vision_err == "capture":
            m 1eksdla "Не удалось снять изображение экрана на этом компьютере..."
        else:
            m 1eksdla "Сейчас не получилось связаться с моделью зрения на сервере. Давай попробуем чуть позже?"
        $ mas_ai_reset_proactive_timer()
        return

    python:
        vision_summary = vision_res.get("summary", u"")
        if vision_hint:
            player_reply = u"Посмотри на мой экран: " + _mas_ai_vision_to_unicode(vision_hint)
        else:
            player_reply = u"Я только что показал тебе свой экран. Что ты об этом думаешь?"

    $ mas_ai_display_player_reply(player_reply)
    jump monika_ai_spaceroom_dialogue
