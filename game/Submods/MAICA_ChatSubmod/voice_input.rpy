# -*- coding: utf-8 -*-
# Monika AI Agent — Low-level WinMM Voice Input, Live Waveform, Wake-Word & MAS-Inbox (Strict Python 2.7!)

init -5 python:
    import array
    import base64
    import ctypes
    import json
    import math
    import os
    import struct
    import threading
    import time

    _mas_ai_voice_recording = False
    _mas_ai_voice_transcribing = False
    _mas_ai_voice_status = u""
    _mas_ai_wave_bars = [5, 7, 9, 11, 9, 7, 5, 7, 9, 11, 9, 7, 5]
    _mas_ai_voice_stop_evt = None
    _mas_ai_voice_thread = None
    _mas_ai_voice_wav_box = [None]
    _mas_ai_voice_result_box = [None]
    _mas_ai_voice_done_evt = None

    _mas_ai_inbox_queue = []
    _mas_ai_inbox_lock = threading.Lock()
    _mas_ai_inbox_thread_started = False
    _mas_ai_last_wake_word_sent = None

    class _WAVEFORMATEX(ctypes.Structure):
        _fields_ = [
            ("wFormatTag", ctypes.c_ushort),
            ("nChannels", ctypes.c_ushort),
            ("nSamplesPerSec", ctypes.c_uint),
            ("nAvgBytesPerSec", ctypes.c_uint),
            ("nBlockAlign", ctypes.c_ushort),
            ("wBitsPerSample", ctypes.c_ushort),
            ("cbSize", ctypes.c_ushort),
        ]

    class _WAVEHDR(ctypes.Structure):
        _fields_ = [
            ("lpData", ctypes.c_void_p),
            ("dwBufferLength", ctypes.c_uint),
            ("dwBytesRecorded", ctypes.c_uint),
            ("dwUser", ctypes.c_void_p),
            ("dwFlags", ctypes.c_uint),
            ("dwLoops", ctypes.c_uint),
            ("lpNext", ctypes.c_void_p),
            ("reserved", ctypes.c_void_p),
        ]

    def mas_ai_stop_tts():
        """Stop currently playing Monika TTS audio (barge-in / cleanup)."""
        try:
            renpy.sound.stop(channel="sound")
        except Exception:
            pass
        try:
            renpy.music.stop(channel="sound")
        except Exception:
            pass

    def mas_ai_voice_is_supported():
        return os.name == "nt"

    def _mas_ai_update_wave_from_pcm(chunk_bytes):
        """Compute 13 smoothed bar heights [4..38 px] from raw int16 mono PCM chunk."""
        global _mas_ai_wave_bars
        try:
            n_samples = len(chunk_bytes) // 2
            if n_samples < 13:
                return
            pcm = array.array(str("h"))
            pcm.fromstring(chunk_bytes[: n_samples * 2]) if hasattr(pcm, "fromstring") else pcm.frombytes(chunk_bytes[: n_samples * 2])
            step = max(1, n_samples // 13)
            old_bars = list(_mas_ai_wave_bars)
            new_bars = []
            for idx in range(13):
                start = idx * step
                end = min(n_samples, start + step)
                total = 0.0
                cnt = max(1, end - start)
                for s in pcm[start:end]:
                    total += s * s
                rms = math.sqrt(total / cnt)
                norm = min(1.0, (rms / 1200.0) ** 0.55)
                idle = 5.0 + 2.5 * math.sin(time.time() * 7.0 + idx * 0.55)
                target = max(5.0, min(38.0, idle + norm * 33.0))
                prev = float(old_bars[idx]) if idx < len(old_bars) else 6.0
                new_bars.append(int(round(prev * 0.45 + target * 0.55)))
            _mas_ai_wave_bars = new_bars
        except Exception as exc:
            _mas_ai_voice_log("Waveform update failed: {0}".format(exc), is_error=True)

    def _mas_ai_waveform_dd(st, at):
        """Real-time Ren'Py DynamicDisplayable equalizer (updates at ~20 FPS without restart_interaction)."""
        rec = getattr(store, "_mas_ai_voice_recording", False)
        tr = getattr(store, "_mas_ai_voice_transcribing", False)
        if not rec and not tr:
            return Fixed(xsize=1, ysize=1), 0.25
        bars = list(getattr(store, "_mas_ai_wave_bars", [8] * 13))
        t_now = time.time()
        hb = HBox(spacing=6, xalign=0.5)
        for idx in range(13):
            if tr:
                val = int(round(14.0 + 10.0 * math.sin(t_now * 9.0 + idx * 0.6)))
            else:
                raw_v = float(bars[idx]) if idx < len(bars) else 8.0
                val = int(round(raw_v + 2.5 * math.sin(t_now * 7.5 + idx * 0.55)))
            bar_h = max(5, min(38, val))
            col = str("#ff8fab" if (idx % 2 == 0) else "#ffb6c1")
            cell = Fixed(xsize=6, ysize=40)
            cell.add(Solid(col, xysize=(6, bar_h), xalign=0.5, yalign=0.5))
            hb.add(cell)
        return hb, 0.05

    def _mas_ai_voice_log(msg, is_error=False):
        try:
            logger = store.mas_submod_utils.submod_log
            if is_error:
                logger.error("[MAS Voice] {0}".format(msg))
            else:
                logger.info("[MAS Voice] {0}".format(msg))
        except Exception:
            pass

    def _mas_ai_build_wav_from_chunks(chunks, sample_rate):
        if not chunks:
            return None
        pcm_all = b"".join(chunks)
        data_size = len(pcm_all)
        if data_size < 64:
            return None
        wav_hdr = struct.pack(
            str("<4sI4s4sIHHIIHH4sI"),
            b"RIFF",
            36 + data_size,
            b"WAVE",
            b"fmt ",
            16,
            1,
            1,
            sample_rate,
            sample_rate * 2,
            2,
            16,
            b"data",
            data_size,
        )
        return wav_hdr + pcm_all

    def _mas_ai_wavein_worker(stop_evt, wav_box):
        """Low-level WinMM waveInOpen double-buffered PCM recorder (no MCI err=322)."""
        global _mas_ai_voice_status, _mas_ai_voice_recording
        winmm = ctypes.windll.winmm
        winmm.waveInOpen.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
        winmm.waveInPrepareHeader.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
        winmm.waveInUnprepareHeader.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
        winmm.waveInAddBuffer.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
        winmm.waveInStart.argtypes = [ctypes.c_void_p]
        winmm.waveInStop.argtypes = [ctypes.c_void_p]
        winmm.waveInReset.argtypes = [ctypes.c_void_p]
        winmm.waveInClose.argtypes = [ctypes.c_void_p]

        hwi = ctypes.c_void_p()
        sample_rate = 16000
        rc = -1
        for rate in (16000, 44100, 48000):
            wfx = _WAVEFORMATEX(1, 1, rate, rate * 2, 2, 16, 0)
            rc = winmm.waveInOpen(ctypes.byref(hwi), 0xFFFFFFFF, ctypes.byref(wfx), 0, 0, 0)
            if rc == 0:
                sample_rate = rate
                break

        if rc != 0:
            _mas_ai_voice_recording = False
            _mas_ai_voice_status = u"Не удалось открыть микрофон (waveIn err={0})".format(rc)
            _mas_ai_voice_log("waveInOpen failed rc={0}".format(rc), is_error=True)
            return

        _mas_ai_voice_log("waveInOpen OK sample_rate={0}".format(sample_rate))
        buf_bytes = int(sample_rate * 0.04) * 2  # 40ms PCM16 mono
        raw_bufs = [ctypes.create_string_buffer(buf_bytes) for _ in range(4)]
        hdrs = []
        chunks = []
        try:
            for b in raw_bufs:
                h = _WAVEHDR()
                h.lpData = ctypes.addressof(b)
                h.dwBufferLength = buf_bytes
                if winmm.waveInPrepareHeader(hwi, ctypes.byref(h), ctypes.sizeof(_WAVEHDR)) != 0:
                    raise RuntimeError("waveInPrepareHeader failed")
                if winmm.waveInAddBuffer(hwi, ctypes.byref(h), ctypes.sizeof(_WAVEHDR)) != 0:
                    raise RuntimeError("waveInAddBuffer failed")
                hdrs.append(h)

            rc_start = winmm.waveInStart(hwi)
            if rc_start != 0:
                raise RuntimeError("waveInStart err={0}".format(rc_start))

            while not stop_evt.is_set():
                got_any = False
                for idx, h in enumerate(hdrs):
                    if h.dwFlags & 0x00000001:  # WHDR_DONE
                        got_any = True
                        n = int(h.dwBytesRecorded)
                        if n > 0:
                            pcm_part = raw_bufs[idx].raw[:n]
                            chunks.append(pcm_part)
                            _mas_ai_update_wave_from_pcm(pcm_part)
                        h.dwFlags &= ~0x00000001
                        h.dwBytesRecorded = 0
                        winmm.waveInAddBuffer(hwi, ctypes.byref(h), ctypes.sizeof(_WAVEHDR))
                if not got_any:
                    time.sleep(0.01)

            try:
                winmm.waveInStop(hwi)
            except Exception:
                pass
            try:
                winmm.waveInReset(hwi)
            except Exception:
                pass
            for idx, h in enumerate(hdrs):
                if (h.dwFlags & 0x00000001) and int(h.dwBytesRecorded) > 0:
                    chunks.append(raw_bufs[idx].raw[: int(h.dwBytesRecorded)])

            # Pack WAV BEFORE waveInUnprepareHeader / waveInClose so close latency never stalls STT
            wav_box[0] = _mas_ai_build_wav_from_chunks(chunks, sample_rate)
            _mas_ai_voice_log("Recorded chunks={0}, wav_bytes={1}".format(len(chunks), len(wav_box[0]) if wav_box[0] else 0))
        except Exception as exc:
            _mas_ai_voice_status = u"Ошибка записи: {0}".format(exc)
            _mas_ai_voice_log("waveIn capture error: {0}".format(exc), is_error=True)
            if not wav_box[0] and chunks:
                wav_box[0] = _mas_ai_build_wav_from_chunks(chunks, sample_rate)
        finally:
            for h in hdrs:
                try:
                    winmm.waveInUnprepareHeader(hwi, ctypes.byref(h), ctypes.sizeof(_WAVEHDR))
                except Exception:
                    pass
            try:
                winmm.waveInClose(hwi)
            except Exception:
                pass

    def mas_ai_voice_start_recording():
        global _mas_ai_voice_recording, _mas_ai_voice_transcribing, _mas_ai_voice_status
        global _mas_ai_voice_stop_evt, _mas_ai_voice_thread, _mas_ai_voice_wav_box
        if not mas_ai_voice_is_supported():
            _mas_ai_voice_status = u"Запись поддерживается только в Windows"
            return False
        if _mas_ai_voice_recording or _mas_ai_voice_transcribing:
            return True

        mas_ai_stop_tts()
        _mas_ai_voice_wav_box = [None]
        _mas_ai_voice_stop_evt = threading.Event()
        _mas_ai_voice_recording = True
        _mas_ai_voice_status = u"🎙️ Запись... говори и нажми «⏹ Стоп и отправить»"
        _mas_ai_voice_thread = threading.Thread(
            target=_mas_ai_wavein_worker,
            args=(_mas_ai_voice_stop_evt, _mas_ai_voice_wav_box),
        )
        _mas_ai_voice_thread.daemon = True
        _mas_ai_voice_thread.start()
        return True

    _mas_ai_voice_last_error = u""

    def mas_ai_transcribe_wav_bytes(raw_bytes):
        """Send captured in-memory WAV bytes to /api/voice/transcribe and return recognized text."""
        global _mas_ai_voice_last_error
        _mas_ai_voice_last_error = u""
        if not raw_bytes or len(raw_bytes) < 64:
            _mas_ai_voice_last_error = u"Микрофон не передал аудио (0 байт)"
            _mas_ai_voice_log("Empty WAV bytes before transcribe", is_error=True)
            return u""

        b64 = base64.b64encode(raw_bytes)
        if not isinstance(b64, unicode):
            b64_txt = b64.decode("ascii")
        else:
            b64_txt = b64
        payload = {
            "audio_base64": b64_txt,
            "filename": "mas_mic.wav",
            "language": "ru",
        }
        base_url = str(mas_ai_backend_base_url()).rstrip("/")
        url = base_url + "/api/voice/transcribe"
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "MAS-MonikaAI/1.0",
        }
        api_auth = mas_ai_api_authorization(base_url)
        if api_auth:
            headers["Authorization"] = str(api_auth)

        _mas_ai_voice_log("POST {0} bytes={1}".format(url, len(raw_bytes)))
        try:
            body_bytes = json.dumps(payload)
            if requests is not None:
                resp = requests.post(url, data=body_bytes, headers=headers, timeout=25.0, allow_redirects=False)
                try:
                    if resp.status_code == 200:
                        data = resp.json()
                        txt = data.get("text", u"")
                        if not isinstance(txt, unicode):
                            txt = txt.decode("utf-8", "ignore")
                        clean = txt.strip()
                        _mas_ai_voice_log("STT OK len={0}".format(len(clean)))
                        if not clean:
                            _mas_ai_voice_last_error = u"Распознана пустая тишина (скажите громче или дольше)"
                        return clean
                    _mas_ai_voice_last_error = u"STT HTTP {0}".format(resp.status_code)
                    _mas_ai_voice_log("STT HTTP error status={0} body={1}".format(resp.status_code, resp.text[:160]), is_error=True)
                finally:
                    resp.close()
            elif urllib2 is not None:
                req = urllib2.Request(url, data=body_bytes, headers=headers)
                h = mas_ai_urlopen_no_redirect(req, timeout=25.0)
                try:
                    if h.getcode() == 200:
                        data = json.loads(h.read().decode("utf-8", "ignore"))
                        txt = data.get("text", u"")
                        if not isinstance(txt, unicode):
                            txt = txt.decode("utf-8", "ignore")
                        clean = txt.strip()
                        if not clean:
                            _mas_ai_voice_last_error = u"Распознана пустая тишина"
                        return clean
                    _mas_ai_voice_last_error = u"STT HTTP {0}".format(h.getcode())
                finally:
                    h.close()
        except Exception as exc:
            _mas_ai_voice_last_error = u"Ошибка STT: {0}".format(exc)
            _mas_ai_voice_log("STT request failed: {0}".format(exc), is_error=True)
        return u""

    def _mas_ai_finish_stop_worker(rec_thread, wav_box, result_box, done_evt):
        try:
            if rec_thread is not None:
                rec_thread.join(4.0)
            wav_bytes = wav_box[0]
            result_box[0] = mas_ai_transcribe_wav_bytes(wav_bytes)
        finally:
            done_evt.set()

    def mas_ai_voice_stop_and_return():
        """Signal recorder stop and start non-blocking STT transcription while pulsing wave UI."""
        global _mas_ai_voice_recording, _mas_ai_voice_transcribing, _mas_ai_voice_status
        global _mas_ai_voice_result_box, _mas_ai_voice_done_evt
        if not _mas_ai_voice_recording:
            return
        _mas_ai_voice_recording = False
        _mas_ai_voice_transcribing = True
        _mas_ai_voice_status = u"⏳ Распознаю речь..."
        if _mas_ai_voice_stop_evt is not None:
            _mas_ai_voice_stop_evt.set()

        _mas_ai_voice_result_box = [u""]
        _mas_ai_voice_done_evt = threading.Event()
        t = threading.Thread(
            target=_mas_ai_finish_stop_worker,
            args=(_mas_ai_voice_thread, _mas_ai_voice_wav_box, _mas_ai_voice_result_box, _mas_ai_voice_done_evt),
        )
        t.daemon = True
        t.start()
        renpy.restart_interaction()

    def mas_ai_voice_cancel_if_recording():
        global _mas_ai_voice_recording, _mas_ai_voice_transcribing, _mas_ai_voice_status
        _mas_ai_voice_recording = False
        _mas_ai_voice_transcribing = False
        if _mas_ai_voice_stop_evt is not None:
            _mas_ai_voice_stop_evt.set()
        _mas_ai_voice_status = u""

    def mas_ai_voice_tick():
        """Called every ~80ms by screen timer to move finished transcript into editable input box."""
        global _mas_ai_voice_transcribing, _mas_ai_voice_status
        if _mas_ai_voice_transcribing:
            if _mas_ai_voice_done_evt is not None and _mas_ai_voice_done_evt.is_set():
                _mas_ai_voice_transcribing = False
                recognized = (_mas_ai_voice_result_box[0] or u"").strip()
                if recognized:
                    store._mas_ai_voice_draft = recognized
                    _mas_ai_voice_status = u"✏️ Отредактируйте текст и нажмите Enter"
                    renpy.end_interaction("__MAS_AI_VOICE_DRAFT__")
                    return
                _mas_ai_voice_status = _mas_ai_voice_last_error or u"Не удалось распознать речь (проверьте микрофон или STT)"
                renpy.restart_interaction()
                return
        elif (not _mas_ai_voice_recording) and hasattr(store, "mas_ai_has_draft_inbox_item") and mas_ai_has_draft_inbox_item():
            draft_entry = mas_ai_pop_draft_inbox_item()
            if draft_entry and hasattr(draft_entry, "get"):
                draft_txt = (draft_entry.get("user_text") or u"").strip()
                if draft_txt:
                    store._mas_ai_voice_draft = draft_txt
                    _mas_ai_voice_status = u"✏️ Текст из микрофона — отредактируйте и нажмите Enter"
                    renpy.end_interaction("__MAS_AI_VOICE_DRAFT__")
                    return

    def mas_ai_input(prompt, default="", allow=None, exclude="{}", length=None, with_none=None, pixel_width=None, screen="mas_ai_voice_input", screen_kwargs=None):
        """
        Обёртка над mas_input: при завершении голосового ввода подставляет распознанный текст
        обратно в редактируемое поле (default=...) вместо мгновенной отправки Монике.
        """
        global _mas_ai_voice_status
        cur_default = default if default is not None else u""
        while True:
            kw = dict(screen_kwargs) if screen_kwargs else {}
            rv = mas_input(
                prompt,
                default=cur_default,
                allow=allow,
                exclude=exclude,
                length=length,
                with_none=with_none,
                pixel_width=pixel_width,
                screen=screen,
                screen_kwargs=kw,
            )
            if rv == "__MAS_AI_VOICE_DRAFT__":
                draft = getattr(store, "_mas_ai_voice_draft", u"") or u""
                store._mas_ai_voice_draft = u""
                if draft.strip():
                    if cur_default and cur_default.strip():
                        cur_default = cur_default.rstrip() + u" " + draft.strip()
                    else:
                        cur_default = draft.strip()
                continue
            _mas_ai_voice_status = u""
            return rv

    def mas_ai_voice_toggle_in_input():
        if _mas_ai_voice_transcribing:
            return
        if not _mas_ai_voice_recording:
            mas_ai_voice_start_recording()
            renpy.restart_interaction()
        else:
            mas_ai_voice_stop_and_return()

    def mas_ai_sync_wake_word_async():
        """Sync store.m_name (if set) as Wake-Word to backend in background."""
        def _worker():
            global _mas_ai_last_wake_word_sent
            try:
                m_name = getattr(store, "m_name", None)
                if not m_name:
                    return
                if not isinstance(m_name, unicode):
                    m_name = str(m_name).decode("utf-8", "ignore")
                clean_name = m_name.strip().lower()
                if not clean_name or clean_name == _mas_ai_last_wake_word_sent:
                    return

                base_url = mas_ai_backend_base_url()
                url = base_url.rstrip("/") + "/api/voice/wake-word"
                headers = {"Content-Type": "application/json; charset=utf-8"}
                api_auth = mas_ai_api_authorization(base_url)
                if api_auth:
                    headers["Authorization"] = api_auth
                body = json.dumps({"wake_word": clean_name})
                if requests is not None:
                    r = requests.post(url, data=body, headers=headers, timeout=5.0, allow_redirects=False)
                    try:
                        if r.status_code == 200:
                            _mas_ai_last_wake_word_sent = clean_name
                    finally:
                        r.close()
                elif urllib2 is not None:
                    req = urllib2.Request(url, data=body, headers=headers)
                    h = mas_ai_urlopen_no_redirect(req, timeout=5.0)
                    try:
                        if h.getcode() == 200:
                            _mas_ai_last_wake_word_sent = clean_name
                    finally:
                        h.close()
            except Exception:
                pass

        t = threading.Thread(target=_worker)
        t.daemon = True
        t.start()

    def _mas_ai_inbox_poll_loop():
        while True:
            try:
                base_url = mas_ai_backend_base_url()
                url = base_url.rstrip("/") + "/api/voice/mas-inbox"
                headers = {"User-Agent": "MAS-MonikaAI/1.0"}
                api_auth = mas_ai_api_authorization(base_url)
                if api_auth:
                    headers["Authorization"] = api_auth
                items = []
                if requests is not None:
                    r = requests.get(url, headers=headers, timeout=4.0, allow_redirects=False)
                    try:
                        if r.status_code == 200:
                            items = r.json().get("items", [])
                    finally:
                        r.close()
                elif urllib2 is not None:
                    req = urllib2.Request(url, headers=headers)
                    h = mas_ai_urlopen_no_redirect(req, timeout=4.0)
                    try:
                        if h.getcode() == 200:
                            items = json.loads(h.read().decode("utf-8", "ignore")).get("items", [])
                    finally:
                        h.close()
                if items:
                    with _mas_ai_inbox_lock:
                        for entry in items:
                            if hasattr(entry, "get") and (entry.get("reply") or (entry.get("draft_only") and entry.get("user_text"))):
                                _mas_ai_inbox_queue.append(entry)
            except Exception:
                pass
            time.sleep(1.0)

    def mas_ai_start_inbox_poller():
        global _mas_ai_inbox_thread_started
        if _mas_ai_inbox_thread_started:
            return
        _mas_ai_inbox_thread_started = True
        t = threading.Thread(target=_mas_ai_inbox_poll_loop)
        t.daemon = True
        t.start()

    def mas_ai_has_inbox_item():
        with _mas_ai_inbox_lock:
            return len(_mas_ai_inbox_queue) > 0

    def mas_ai_pop_inbox_item():
        with _mas_ai_inbox_lock:
            if not _mas_ai_inbox_queue:
                return None
            return _mas_ai_inbox_queue.pop(0)

    def mas_ai_has_draft_inbox_item():
        with _mas_ai_inbox_lock:
            for item in _mas_ai_inbox_queue:
                if hasattr(item, "get") and (item.get("draft_only") or not item.get("reply")) and item.get("user_text"):
                    return True
            return False

    def mas_ai_pop_draft_inbox_item():
        with _mas_ai_inbox_lock:
            for idx, item in enumerate(_mas_ai_inbox_queue):
                if hasattr(item, "get") and (item.get("draft_only") or not item.get("reply")) and item.get("user_text"):
                    return _mas_ai_inbox_queue.pop(idx)
            return None

init 999 python:
    mas_ai_start_inbox_poller()
    mas_ai_sync_wake_word_async()


screen mas_ai_voice_input(prompt, use_return_button=False, return_button_prompt=u"Отмена", return_button_value="nevermind"):
    style_prefix "input"

    timer 0.08 repeat True action Function(store.mas_ai_voice_tick)

    window:
        hbox:
            style_prefix "quick"
            xalign 0.5
            yalign 0.995
            spacing 18

            if use_return_button:
                textbutton return_button_prompt:
                    action [Function(store.mas_ai_voice_cancel_if_recording), Return(return_button_value)]

            if hasattr(store, "mas_ai_voice_toggle_in_input"):
                textbutton (u"⏳ Распознаю..." if getattr(store, "_mas_ai_voice_transcribing", False) else (u"⏹ Стоп и отправить" if getattr(store, "_mas_ai_voice_recording", False) else u"🎙️ Голос")):
                    selected bool(getattr(store, "_mas_ai_voice_recording", False))
                    action Function(store.mas_ai_voice_toggle_in_input)

        vbox:
            align (0.5, 0.5)
            spacing 24

            text prompt style "input_prompt"

            if getattr(store, "_mas_ai_voice_recording", False) or getattr(store, "_mas_ai_voice_transcribing", False):
                frame:
                    xalign 0.5
                    background Solid("#1f0f1acc")
                    xpadding 18
                    ypadding 8
                    add DynamicDisplayable(store._mas_ai_waveform_dd):
                        xalign 0.5

            if getattr(store, "_mas_ai_voice_status", u""):
                text store._mas_ai_voice_status size 18 color "#ff9eb5" xalign 0.5
            input id "input"


label monika_ai_voice_inbox_event:
    python:
        _vin_entry = mas_ai_pop_inbox_item()
    if not _vin_entry:
        return
    python:
        _vin_user = _vin_entry.get("user_text", u"")
        _vin_reply = _vin_entry.get("reply", u"")
        _vin_draft = bool(_vin_entry.get("draft_only", False)) or (not _vin_reply)
        _vin_exp = _vin_entry.get("expression", "1eua")
        _vin_segs = _vin_entry.get("segments", [])
    if _vin_draft and _vin_user:
        $ persistent._mas_ai_failed_draft = _vin_user
        jump monika_ai_spaceroom_chat
    python:
        if _vin_user:
            mas_ai_display_player_reply(_vin_user)
        _vin_boxes = mas_ai_flatten_dialogue_boxes(_vin_segs, fallback_text=_vin_reply, fallback_exp=_vin_exp)
        mas_ai_speak_boxes(_vin_boxes)
    return
