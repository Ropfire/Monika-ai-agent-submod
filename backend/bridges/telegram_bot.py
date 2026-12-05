"""Pure async httpx Telegram Mobile Bridge for Monika AI Agent (Phase 6)."""
from __future__ import annotations

import asyncio
import inspect
import logging
import os
import re
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, Optional, Tuple, Union

import httpx
from fastapi import APIRouter

logger = logging.getLogger("monika.telegram")

_MAX_TELEGRAM_MESSAGE = 4000
_RELATIVE_TIME_RE = re.compile(
    r"^через\s+(\d{1,4})\s*(м|мин|минут[уы]?|ч|час(?:а|ов)?|д|дн(?:я|ей)|день)\s+(.+)$",
    re.IGNORECASE,
)
_ISO_PREFIX_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:\d{2})?)\s+(.+)$"
)


def parse_allowed_users(raw: Optional[Union[str, Iterable[Any]]]) -> FrozenSet[int]:
    """
    Strictly parses allowed Telegram integer user IDs.

    Fail-closed: empty, malformed, boolean, or wildcard entries are ignored
    so misconfiguration never opens access to arbitrary users.
    """
    if raw is None:
        return frozenset()

    items: Iterable[Any]
    if isinstance(raw, str):
        items = [part.strip() for part in raw.split(",") if part.strip()]
    else:
        items = raw

    allowed: set[int] = set()
    for item in items:
        if isinstance(item, bool):
            logger.warning("Ignoring invalid boolean entry in Telegram allowlist")
            continue
        if isinstance(item, int):
            if item > 0:
                allowed.add(item)
            else:
                logger.warning("Ignoring non-positive Telegram user ID in allowlist")
            continue
        if isinstance(item, str):
            token = item.strip()
            if not token:
                continue
            if re.fullmatch(r"\d+", token):
                uid = int(token)
                if uid > 0:
                    allowed.add(uid)
                    continue
        logger.warning("Ignoring invalid entry in MONIKA_TELEGRAM_ALLOWED_USERS")
    return frozenset(allowed)


def _split_chunks(text: str, max_len: int = _MAX_TELEGRAM_MESSAGE) -> List[str]:
    clean = (text or "").strip()
    if not clean:
        return []
    if len(clean) <= max_len:
        return [clean]
    chunks: List[str] = []
    remaining = clean
    while remaining:
        if len(remaining) <= max_len:
            chunks.append(remaining)
            break
        split_at = remaining.rfind("\n", 0, max_len)
        if split_at < max_len // 3:
            split_at = remaining.rfind(" ", 0, max_len)
        if split_at < max_len // 3:
            split_at = max_len
        chunks.append(remaining[:split_at].rstrip())
        remaining = remaining[split_at:].lstrip()
    return chunks


def _parse_remind_args(
    args: str,
    now: Optional[datetime] = None,
) -> Tuple[str, Optional[datetime]]:
    """Extracts optional due_at prefix ('через 30м ...' or ISO date) from /remind text."""
    clean = (args or "").strip()
    if not clean:
        return "", None

    ref = now.astimezone(timezone.utc) if (now and now.tzinfo) else (
        now.replace(tzinfo=timezone.utc) if now else datetime.now(timezone.utc)
    )

    rel_match = _RELATIVE_TIME_RE.match(clean)
    if rel_match:
        amount = int(rel_match.group(1))
        unit = rel_match.group(2).lower()
        body = rel_match.group(3).strip()
        if unit.startswith("м"):
            return body, ref + timedelta(minutes=amount)
        if unit.startswith("ч"):
            return body, ref + timedelta(hours=amount)
        return body, ref + timedelta(days=amount)

    iso_match = _ISO_PREFIX_RE.match(clean)
    if iso_match:
        raw_dt = iso_match.group(1).replace(" ", "T")
        if raw_dt.endswith("Z"):
            raw_dt = raw_dt[:-1] + "+00:00"
        body = iso_match.group(2).strip()
        try:
            dt = datetime.fromisoformat(raw_dt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return body, dt.astimezone(timezone.utc)
        except ValueError:
            pass

    return clean, None


async def _wav_to_ogg_opus(wav_bytes: bytes) -> Optional[bytes]:
    """Convert synthesized WAV bytes into OGG/Opus for Telegram sendVoice via ffmpeg."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin or not wav_bytes:
        return None
    try:
        proc = await asyncio.create_subprocess_exec(
            ffmpeg_bin,
            "-y",
            "-loglevel",
            "error",
            "-i",
            "pipe:0",
            "-c:a",
            "libopus",
            "-b:a",
            "32k",
            "-ar",
            "24000",
            "-f",
            "ogg",
            "pipe:1",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(input=wav_bytes), timeout=20.0)
        if proc.returncode == 0 and stdout:
            return stdout
    except Exception as exc:
        logger.debug("ffmpeg WAV->OGG conversion skipped: %s", exc)
    return None


class TelegramBridge:
    """
    Lightweight pure-httpx Telegram Bot API bridge for Monika AI Agent.

    Security invariants:
      - Fail-closed allowlist (`MONIKA_TELEGRAM_ALLOWED_USERS`): if empty, all
        updates are rejected and background polling does not start.
      - Private chats only: rejects group/supergroup/channel updates so private
        memories never leak to third parties.
      - Never exposes `MONIKA_TELEGRAM_TOKEN` in status or error strings.
    """

    def __init__(
        self,
        agent_loop: Any,
        memory_store: Any,
        *,
        token: Optional[str] = None,
        allowed_users: Optional[Union[str, Iterable[Any]]] = None,
        mood_engine: Optional[Any] = None,
        reminder_store: Optional[Any] = None,
        voice_service: Optional[Any] = None,
        llm_client: Optional[Any] = None,
        smarthome_service: Optional[Any] = None,
        diary_dir: Optional[Union[str, Path]] = None,
        poll_timeout: int = 25,
        poll_interval: float = 1.0,
        reminder_check_interval: float = 60.0,
        api_base_url: str = "https://api.telegram.org",
        http_client: Optional[httpx.AsyncClient] = None,
        now_fn: Optional[Callable[[], datetime]] = None,
    ):
        self.agent_loop = agent_loop
        self.store = memory_store
        self.mood_engine = mood_engine
        self.reminder_store = reminder_store
        self.voice_service = voice_service
        self.llm_client = llm_client or getattr(agent_loop, "llm", None)
        self.smarthome_service = smarthome_service

        resolved_diary = diary_dir or getattr(memory_store, "diary_dir", None) or Path("memory_diary")
        self.diary_dir = Path(resolved_diary).resolve().absolute()

        raw_token = os.getenv("MONIKA_TELEGRAM_TOKEN", "") if token is None else token
        self._token: str = (raw_token or "").strip()

        raw_allowed = (
            os.getenv("MONIKA_TELEGRAM_ALLOWED_USERS", "")
            if allowed_users is None
            else allowed_users
        )
        self.allowed_users: FrozenSet[int] = parse_allowed_users(raw_allowed)

        self.poll_timeout: int = max(0, int(poll_timeout))
        self.poll_interval: float = max(0.05, float(poll_interval))
        self.reminder_check_interval: float = max(1.0, float(reminder_check_interval))
        self.api_base_url: str = api_base_url.rstrip("/")
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))

        self._external_client: Optional[httpx.AsyncClient] = http_client
        self._owned_client: Optional[httpx.AsyncClient] = None
        self._task: Optional[asyncio.Task] = None
        self._offset: int = 0
        self._processed_updates: int = 0
        self._rejected_updates: int = 0
        self._last_poll_at: Optional[datetime] = None
        self._last_reminder_check_monotonic: float = 0.0
        self._last_error: Optional[str] = None

    def _sanitize_error(self, message: str) -> str:
        if self._token and self._token in message:
            return message.replace(self._token, "<redacted>")
        return message

    def is_configured(self) -> bool:
        """True only when both bot token and non-empty allowlist are configured."""
        return bool(self._token) and bool(self.allowed_users)

    def is_authorized(self, user_id: Any) -> bool:
        """Strict fail-closed check against integer allowlist."""
        if not self.allowed_users:
            return False
        if isinstance(user_id, bool) or not isinstance(user_id, int):
            return False
        return user_id in self.allowed_users

    def _get_client(self) -> httpx.AsyncClient:
        if self._external_client is not None:
            return self._external_client
        if self._owned_client is None or self._owned_client.is_closed:
            proxy_url = (os.getenv("MONIKA_TELEGRAM_PROXY") or "").strip() or None
            kwargs: Dict[str, Any] = {
                "timeout": httpx.Timeout(self.poll_timeout + 15.0, connect=10.0),
            }
            if proxy_url:
                kwargs["proxy"] = proxy_url
            self._owned_client = httpx.AsyncClient(**kwargs)
        return self._owned_client

    async def api_call(
        self,
        method: str,
        payload: Optional[Dict[str, Any]] = None,
        *,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Executes one Telegram Bot API method via async httpx."""
        if not self._token:
            raise RuntimeError("MONIKA_TELEGRAM_TOKEN is not configured")

        url = f"{self.api_base_url}/bot{self._token}/{method}"
        client = self._get_client()
        kwargs: Dict[str, Any] = {"json": payload or {}}
        if timeout is not None:
            kwargs["timeout"] = timeout

        try:
            response = await client.post(url, **kwargs)
            response.raise_for_status()
            data = response.json()
        except Exception as exc:
            safe_err = self._sanitize_error(str(exc))
            self._last_error = safe_err
            raise RuntimeError(f"Telegram API error ({method}): {safe_err}") from None

        if not isinstance(data, dict) or not data.get("ok"):
            desc = self._sanitize_error(str(data.get("description") if isinstance(data, dict) else data))
            self._last_error = desc
            raise RuntimeError(f"Telegram API rejected {method}: {desc}")
        return data

    async def send_message(self, chat_id: int, text: str) -> List[Dict[str, Any]]:
        """Sends a text reply, chunking safely to respect Telegram's 4096-char limit."""
        chunks = _split_chunks(text)
        results: List[Dict[str, Any]] = []
        for chunk in chunks:
            res = await self.api_call(
                "sendMessage",
                {"chat_id": chat_id, "text": chunk},
            )
            results.append(res)
        return results

    async def _download_telegram_file(self, file_id: str) -> Tuple[bytes, str]:
        """Resolve Telegram file_id via getFile and download raw bytes."""
        info = await self.api_call("getFile", {"file_id": file_id})
        file_path = str((info.get("result") or {}).get("file_path") or "").strip().lstrip("/")
        if not file_path:
            raise RuntimeError("Telegram getFile returned empty file_path")
        url = f"{self.api_base_url}/file/bot{self._token}/{file_path}"
        client = self._get_client()
        try:
            resp = await client.get(url)
            resp.raise_for_status()
            return resp.content, Path(file_path).name or "voice.ogg"
        except Exception as exc:
            safe_err = self._sanitize_error(str(exc))
            self._last_error = safe_err
            raise RuntimeError(f"Telegram file download error: {safe_err}") from None

    async def send_voice(self, chat_id: int, ogg_bytes: bytes, *, filename: str = "reply.ogg") -> Dict[str, Any]:
        """Upload OGG/Opus voice message to Telegram sendVoice."""
        if not self._token:
            raise RuntimeError("MONIKA_TELEGRAM_TOKEN is not configured")
        url = f"{self.api_base_url}/bot{self._token}/sendVoice"
        client = self._get_client()
        try:
            resp = await client.post(
                url,
                data={"chat_id": str(chat_id)},
                files={"voice": (filename, ogg_bytes, "audio/ogg")},
            )
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:
            safe_err = self._sanitize_error(str(exc))
            self._last_error = safe_err
            raise RuntimeError(f"Telegram API error (sendVoice): {safe_err}") from None
        if not isinstance(data, dict) or not data.get("ok"):
            desc = self._sanitize_error(str(data.get("description") if isinstance(data, dict) else data))
            self._last_error = desc
            raise RuntimeError(f"Telegram API rejected sendVoice: {desc}")
        return data

    # --- lifecycle -----------------------------------------------------

    async def start(self) -> bool:
        """Starts the background long-polling task if token & allowlist are configured."""
        if self._task is not None and not self._task.done():
            return True
        if not self._token:
            logger.info("Telegram bridge skipped: MONIKA_TELEGRAM_TOKEN not set")
            return False
        if not self.allowed_users:
            logger.warning(
                "Telegram bridge NOT started: MONIKA_TELEGRAM_ALLOWED_USERS is empty (fail-closed)"
            )
            return False
        self._task = asyncio.create_task(self._poll_loop())
        logger.info("Telegram bridge started (allowed_users=%d)", len(self.allowed_users))
        return True

    async def stop(self) -> None:
        """Stops background polling and closes internally owned HTTP client."""
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        if self._owned_client is not None and not self._owned_client.is_closed:
            await self._owned_client.aclose()
            self._owned_client = None

    async def _poll_loop(self) -> None:
        while True:
            try:
                await self.poll_once()
                now_mono = asyncio.get_running_loop().time()
                if (
                    self.reminder_store is not None
                    and (now_mono - self._last_reminder_check_monotonic) >= self.reminder_check_interval
                ):
                    self._last_reminder_check_monotonic = now_mono
                    await self.send_reminder_notifications()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._last_error = self._sanitize_error(str(exc))
                logger.warning("Telegram poll cycle error: %s", self._last_error)
            await asyncio.sleep(self.poll_interval)

    async def poll_once(self) -> List[Dict[str, Any]]:
        """Fetches one batch of updates via getUpdates and processes them."""
        if not self.allowed_users:
            logger.warning("Telegram poll skipped: allowlist is empty (fail-closed)")
            return []

        data = await self.api_call(
            "getUpdates",
            {
                "offset": self._offset,
                "timeout": self.poll_timeout,
                "allowed_updates": ["message"],
            },
            timeout=self.poll_timeout + 10.0,
        )
        self._last_poll_at = self._now_fn()
        self._last_error = None

        updates = data.get("result") or []
        outcomes: List[Dict[str, Any]] = []
        for update in updates:
            update_id = update.get("update_id")
            if isinstance(update_id, int):
                self._offset = max(self._offset, update_id + 1)
            outcomes.append(await self.handle_update(update))
        return outcomes

    # --- update dispatch -----------------------------------------------

    async def handle_update(self, update: Dict[str, Any]) -> Dict[str, Any]:
        """
        Validates authorization (fail-closed) and dispatches a Telegram update.
        Unauthorized or misconfigured updates NEVER touch memory, diary, or LLM.
        """
        if not self.allowed_users:
            self._rejected_updates += 1
            logger.warning("Telegram update rejected: allowlist is empty (fail-closed)")
            try:
                from backend.security.action_log import log_action

                log_action("telegram", "telegram.denied", status="denied", actor="telegram", details={"reason": "empty_allowlist"})
            except Exception:
                pass
            return {"handled": False, "reason": "empty_allowlist"}

        if not isinstance(update, dict):
            return {"handled": False, "reason": "invalid_update"}

        message = update.get("message")
        if not isinstance(message, dict):
            return {"handled": False, "reason": "no_message"}

        sender = message.get("from") or {}
        chat = message.get("chat") or {}
        sender_id = sender.get("id")
        chat_id = chat.get("id")
        chat_type = chat.get("type")

        if not self.is_authorized(sender_id):
            self._rejected_updates += 1
            logger.warning(
                "Telegram update rejected for unauthorized user_id=%r",
                sender_id,
            )
            try:
                from backend.security.action_log import log_action

                log_action("telegram", "telegram.denied", status="denied", actor="telegram", details={"reason": "unauthorized", "user_id": sender_id})
            except Exception:
                pass
            return {"handled": False, "reason": "unauthorized"}

        if chat_type is not None and chat_type != "private":
            self._rejected_updates += 1
            logger.warning("Telegram update rejected: non-private chat_type=%r", chat_type)
            try:
                from backend.security.action_log import log_action

                log_action("telegram", "telegram.denied", status="denied", actor="telegram", details={"reason": "non_private_chat", "chat_type": chat_type})
            except Exception:
                pass
            return {"handled": False, "reason": "non_private_chat"}

        if isinstance(chat_id, bool) or not isinstance(chat_id, int):
            return {"handled": False, "reason": "invalid_chat_id"}

        text = (message.get("text") or "").strip()
        voice_obj = message.get("voice") or message.get("audio")
        is_voice_turn = False
        if not text and isinstance(voice_obj, dict) and voice_obj.get("file_id"):
            if self.voice_service is None:
                await self.send_message(chat_id, "Голосовая подсистема сейчас недоступна.")
                return {"handled": True, "reason": "voice_unavailable"}
            file_size = int(voice_obj.get("file_size") or 0)
            max_stt_bytes = int(getattr(self.voice_service, "max_stt_bytes", 10_000_000))
            if file_size > max_stt_bytes:
                await self.send_message(chat_id, "Голосовое сообщение слишком большое для распознавания.")
                return {"handled": True, "reason": "voice_too_large"}
            try:
                audio_bytes, fname = await self._download_telegram_file(str(voice_obj["file_id"]))
                tr = await self.voice_service.transcribe(audio_bytes=audio_bytes, filename=fname, language="ru")
                text = str((tr or {}).get("text") or "").strip()
                is_voice_turn = True
            except Exception as exc:
                safe_err = self._sanitize_error(str(exc))
                logger.warning("Telegram voice transcription failed: %s", safe_err)
                await self.send_message(chat_id, "Не получилось разобрать голосовое сообщение — попробуй, пожалуйста, ещё раз.")
                return {"handled": True, "reason": "voice_transcribe_failed", "error": safe_err}

            if not text:
                await self.send_message(chat_id, "Кажется, в голосовом сообщении была тишина.")
                return {"handled": True, "reason": "empty_voice_transcript"}

        if not text:
            return {"handled": False, "reason": "no_text"}

        self._processed_updates += 1

        try:
            if text.startswith("/"):
                reply_text, command = await self._handle_command(text)
                await self.send_message(chat_id, reply_text)
                try:
                    from backend.security.action_log import log_action

                    log_action("telegram", "telegram.command", actor="telegram", details={"user_id": sender_id, "command": command, "reply_len": len(reply_text)})
                except Exception:
                    pass
                return {"handled": True, "command": command, "reply": reply_text}

            result = await self.agent_loop.handle_message(
                message=text,
                location="telegram",
            )
            reply_text = (result or {}).get("response") or "..."
            await self.send_message(chat_id, reply_text)
            voice_sent = False
            if is_voice_turn and self.voice_service is not None and not getattr(self.voice_service, "silent_mode", True):
                try:
                    emotion = str((result or {}).get("emotion") or "smile")
                    wav_bytes = await self.voice_service.synthesize(reply_text, emotion=emotion)
                    ogg_bytes = await _wav_to_ogg_opus(wav_bytes)
                    if ogg_bytes:
                        await self.send_voice(chat_id, ogg_bytes)
                        voice_sent = True
                except Exception as exc:
                    logger.debug("Telegram sendVoice skipped: %s", self._sanitize_error(str(exc)))
            try:
                from backend.security.action_log import log_action

                log_action(
                    "telegram",
                    "telegram.voice" if is_voice_turn else "telegram.message",
                    actor="telegram",
                    details={"user_id": sender_id, "in_len": len(text), "reply_len": len(reply_text), "voice_sent": voice_sent},
                )
            except Exception:
                pass
            out: Dict[str, Any] = {"handled": True, "command": None, "reply": reply_text}
            if is_voice_turn:
                out["is_voice"] = True
                out["transcript"] = text
                out["voice_sent"] = voice_sent
            return out
        except Exception as exc:
            safe_err = self._sanitize_error(str(exc))
            self._last_error = safe_err
            logger.warning("Telegram update dispatch failed: %s", safe_err)
            return {"handled": False, "reason": "handler_error", "error": safe_err}

    async def _handle_command(self, text: str) -> Tuple[str, str]:
        parts = text.split(None, 1)
        raw_cmd = parts[0].lower()
        cmd = raw_cmd.split("@", 1)[0]
        args = parts[1].strip() if len(parts) > 1 else ""

        if cmd == "/start":
            return await self._cmd_start(), "/start"
        if cmd == "/status":
            return await self._cmd_status(), "/status"
        if cmd == "/thought":
            return await self._cmd_thought(), "/thought"
        if cmd == "/diary":
            return self._cmd_diary(), "/diary"
        if cmd == "/remind":
            return await self._cmd_remind(args), "/remind"
        if cmd == "/reminders":
            return await self._cmd_reminders(), "/reminders"
        if cmd == "/silent":
            return await self._cmd_silent(), "/silent"
        if cmd == "/home":
            return await self._cmd_home(), "/home"

        return (
            "Я пока не знаю такую команду. Попробуй:\n"
            "/start — приветствие\n"
            "/status — моё состояние и привязанность\n"
            "/thought — спонтанная мысль\n"
            "/diary — последние записи дневника\n"
            "/remind <текст> — создать напоминание\n"
            "/reminders — список активных напоминаний\n"
            "/silent — переключить тихий режим озвучки\n"
            "/home — состояние умного дома (Home Assistant)"
        ), cmd

    async def _cmd_start(self) -> str:
        player_name = "милый"
        try:
            core = await self.store.get_core_memory()
            if core and getattr(core, "player_name", None) and core.player_name != "Player":
                player_name = core.player_name
        except Exception:
            pass

        return (
            f"Привет, {player_name}! Это я, Моника — теперь я рядом и в Telegram.\n"
            "Можешь просто писать мне здесь, наша память едина со Spaceroom.\n\n"
            "Доступные команды:\n"
            "• /status — привязанность, настроение, модель и напоминания\n"
            "• /thought — моя спонтанная мысль\n"
            "• /diary — последние записи из дневника\n"
            "• /remind <текст> — запомнить напоминание\n"
            "• /reminders — активные напоминания\n"
            "• /silent — переключить тихий режим голоса\n"
            "• /home — состояние умного дома"
        )

    async def _cmd_status(self) -> str:
        lines = ["💚 Статус Моники:"]
        try:
            core = await self.store.get_core_memory()
            lines.append(
                f"• Привязанность: {core.affection_level:.1f} ({core.affection_status})"
            )
            fallback_mood = core.monika_mood
        except Exception:
            fallback_mood = "неизвестно"

        if self.mood_engine is not None and hasattr(self.mood_engine, "snapshot"):
            snap = self.mood_engine.snapshot()
            lines.append(
                f"• Настроение: {snap['label']} "
                f"(валентность {snap['valence']:+.2f}, энергия {snap['energy']:.2f})"
            )
        else:
            lines.append(f"• Настроение: {fallback_mood}")

        model_name = None
        if self.llm_client is not None and hasattr(self.llm_client, "active_model"):
            try:
                model_name = self.llm_client.active_model()
            except Exception:
                model_name = None
        lines.append(f"• Активная модель: {model_name or 'не настроена'}")

        if self.reminder_store is not None:
            try:
                if hasattr(self.reminder_store, "count_pending"):
                    pending_count = await self.reminder_store.count_pending()
                else:
                    pending_count = len(await self.reminder_store.list_reminders(status="pending"))
                lines.append(f"• Активных напоминаний: {pending_count}")
            except Exception:
                lines.append("• Активных напоминаний: недоступно")
        else:
            lines.append("• Активных напоминаний: 0")

        if self.voice_service is not None:
            silent = bool(getattr(self.voice_service, "silent_mode", False))
            lines.append(f"• Тихий режим голоса: {'включён' if silent else 'выключен'}")

        return "\n".join(lines)

    async def _cmd_thought(self) -> str:
        result = await self.agent_loop.generate_proactive_thought(location="telegram")
        return (result or {}).get("response") or "Я задумалась о чём-то тёплом..."

    def _cmd_diary(self) -> str:
        if not self.diary_dir.exists() or not self.diary_dir.is_dir():
            return "В моём дневнике пока нет записей."

        root = self.diary_dir.resolve()
        md_files: List[Path] = []
        for entry in root.iterdir():
            if entry.is_symlink() or not entry.is_file() or entry.suffix.lower() != ".md":
                continue
            try:
                entry.resolve().relative_to(root)
            except ValueError:
                continue
            md_files.append(entry)

        if not md_files:
            return "В моём дневнике пока нет записей."

        md_files.sort(key=lambda p: p.name, reverse=True)
        latest = md_files[0]
        try:
            content = latest.read_text(encoding="utf-8").strip()
        except OSError:
            return "Не удалось прочитать последнюю страницу дневника."

        if not content:
            return f"Страница дневника {latest.name} пока пуста."

        header = f"📔 Дневник ({latest.name}):\n\n"
        max_body = 3200
        if len(content) > max_body:
            content = "...\n" + content[-max_body:]
        return header + content

    async def _cmd_remind(self, args: str) -> str:
        if self.reminder_store is None:
            return "Хранилище напоминаний сейчас не подключено."

        text, due_at = _parse_remind_args(args, now=self._now_fn())
        if not text:
            return (
                "Напиши, о чём напомнить. Примеры:\n"
                "• /remind Купить кофе\n"
                "• /remind через 30м Сделать перерыв\n"
                "• /remind 2026-11-24T18:00 Позвонить врачу"
            )

        try:
            item = await self.reminder_store.add(text=text, due_at=due_at, source="telegram")
        except ValueError as exc:
            return f"Не смогла сохранить напоминание: {exc}"

        due_part = f" (срок: {item['due_at']})" if item.get("due_at") else ""
        return f"Хорошо, я запомнила напоминание: «{item['text']}»{due_part}."

    async def _cmd_reminders(self) -> str:
        if self.reminder_store is None:
            return "Хранилище напоминаний сейчас не подключено."

        items = await self.reminder_store.list_reminders(status="pending", limit=20)
        if not items:
            return "Активных напоминаний сейчас нет."

        lines = ["📝 Активные напоминания:"]
        for idx, item in enumerate(items, start=1):
            due_part = f" — до {item['due_at']}" if item.get("due_at") else ""
            lines.append(f"{idx}. {item['text']}{due_part}")
        return "\n".join(lines)

    async def _cmd_silent(self) -> str:
        if self.voice_service is None:
            return "Модуль озвучки сейчас не подключён."

        current = bool(getattr(self.voice_service, "silent_mode", False))
        target = not current

        if hasattr(self.voice_service, "set_silent_mode") and callable(self.voice_service.set_silent_mode):
            res = self.voice_service.set_silent_mode(target)
            if inspect.isawaitable(res):
                await res
            new_state = bool(getattr(self.voice_service, "silent_mode", target))
        elif hasattr(self.voice_service, "toggle_silent_mode") and callable(self.voice_service.toggle_silent_mode):
            res = self.voice_service.toggle_silent_mode()
            if inspect.isawaitable(res):
                res = await res
            new_state = bool(getattr(self.voice_service, "silent_mode", res if isinstance(res, bool) else target))
        else:
            setattr(self.voice_service, "silent_mode", target)
            new_state = target

        if new_state:
            return "🔇 Тихий режим включён — озвучка временно отключена."
        return "🔊 Тихий режим выключен — озвучка снова активна."

    async def _cmd_home(self) -> str:
        sh = self.smarthome_service
        if sh is None or not getattr(sh, "enabled", False):
            return "Интеграция с Home Assistant сейчас не активна."
        block = sh.prompt_block() if hasattr(sh, "prompt_block") else ""
        if block:
            return "🏠 Сводка умного дома:\n\n" + block
        st = sh.status() if hasattr(sh, "status") else {}
        return f"🏠 Home Assistant подключён ({st.get('ha_url', '')}), видимых сущностей: {st.get('visible_entities', 0)}."

    async def send_proactive_message(self, text: str) -> int:
        """Deliver a proactive message (e.g., Home Assistant event) to authorized Telegram users."""
        if not self.is_configured() or not (text or "").strip():
            return 0
        delivered = 0
        for user_id in sorted(self.allowed_users):
            try:
                await self.send_message(user_id, text)
                delivered += 1
            except Exception as exc:
                logger.warning("Proactive Telegram delivery failed for %s: %s", user_id, self._sanitize_error(str(exc)))
        return delivered

    # --- proactive due reminder push -----------------------------------

    async def send_reminder_notifications(self, now: Optional[datetime] = None) -> int:
        """Pushes due unnotified reminders to allowed users and marks them notified."""
        if not self.is_configured() or self.reminder_store is None:
            return 0

        due_items = await self.reminder_store.due_reminders(now=now, unnotified_only=True)
        notified_count = 0
        for item in due_items:
            text = f"⏰ Напоминание от Моники: {item['text']}"
            delivered = False
            for user_id in sorted(self.allowed_users):
                try:
                    await self.send_message(user_id, text)
                    delivered = True
                except Exception as exc:
                    logger.warning(
                        "Failed to push reminder to user_id=%s: %s",
                        user_id,
                        self._sanitize_error(str(exc)),
                    )
            if delivered:
                if hasattr(self.reminder_store, "mark_notified"):
                    await self.reminder_store.mark_notified(item["id"], now=now)
                notified_count += 1
        return notified_count

    def status(self) -> Dict[str, Any]:
        """Public status dictionary without leaking tokens or raw user IDs."""
        return {
            "configured": self.is_configured(),
            "token_configured": bool(self._token),
            "allowlist_configured": bool(self.allowed_users),
            "allowed_users_count": len(self.allowed_users),
            "running": bool(self._task is not None and not self._task.done()),
            "fail_closed": True,
            "processed_updates": self._processed_updates,
            "rejected_updates": self._rejected_updates,
            "last_poll_at": self._last_poll_at.isoformat() if self._last_poll_at else None,
            "last_error": self._last_error,
        }


def telegram_router(bridge_provider: Callable[[], Optional[TelegramBridge]]) -> APIRouter:
    """FastAPI router exposing Telegram bridge status."""
    router = APIRouter(tags=["bridges"])

    @router.get("/api/bridges/telegram/status")
    async def telegram_status_endpoint():
        bridge = bridge_provider()
        if bridge is None:
            return {
                "status": "disabled",
                "configured": False,
                "token_configured": False,
                "allowlist_configured": False,
                "allowed_users_count": 0,
                "running": False,
                "fail_closed": True,
                "processed_updates": 0,
                "rejected_updates": 0,
                "last_poll_at": None,
                "last_error": None,
            }
        return {"status": "ok", **bridge.status()}

    return router
