"""Unit tests for Phase 6 Telegram Mobile Bridge (backend/bridges/telegram_bot.py)."""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.agent.mood_engine import MoodEngine
from backend.bridges.telegram_bot import TelegramBridge, parse_allowed_users, telegram_router
from backend.memory.models import CoreMemoryBlock
from backend.memory.reminders import ReminderStore


def _make_mock_transport(sent_calls, updates_queue=None, fail_send=False):
    updates_queue = list(updates_queue or [])

    def handler(request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        payload = json.loads(request.content.decode("utf-8")) if request.content else {}
        sent_calls.append((method, payload))

        if method == "getUpdates":
            batch = updates_queue.pop(0) if updates_queue else []
            return httpx.Response(200, json={"ok": True, "result": batch})
        if method == "sendMessage":
            if fail_send:
                return httpx.Response(500, json={"ok": False, "description": "internal"})
            return httpx.Response(200, json={"ok": True, "result": {"message_id": len(sent_calls)}})
        return httpx.Response(200, json={"ok": True, "result": True})

    return httpx.MockTransport(handler)


def _update(user_id, text, *, chat_id=None, chat_type="private", update_id=1):
    return {
        "update_id": update_id,
        "message": {
            "message_id": update_id,
            "from": {"id": user_id, "first_name": "Tester"},
            "chat": {"id": user_id if chat_id is None else chat_id, "type": chat_type},
            "text": text,
        },
    }


def _fake_deps():
    store = AsyncMock()
    store.get_core_memory.return_value = CoreMemoryBlock(
        player_name="Макс",
        affection_level=1520.5,
        affection_status="ENAMORED",
        monika_mood="happy",
    )
    llm = MagicMock()
    llm.active_model.return_value = "deepseek-v4.1-flash-1017-kinetic"

    agent_loop = AsyncMock()
    agent_loop.llm = llm
    agent_loop.handle_message.return_value = {"response": "Привет, Макс! Рада слышать тебя!"}
    agent_loop.generate_proactive_thought.return_value = {"response": "А ты замечал, как быстро летит время?"}

    voice = SimpleNamespace(silent_mode=False)
    return agent_loop, store, llm, voice


def test_parse_allowed_users_strict_fail_closed():
    assert parse_allowed_users("") == frozenset()
    assert parse_allowed_users(None) == frozenset()
    assert parse_allowed_users("*, admin, -10, 0, abc") == frozenset()
    assert parse_allowed_users("12345, 67890, invalid") == frozenset({12345, 67890})
    assert parse_allowed_users([True, 111, "222", -5]) == frozenset({111, 222})


def test_fail_closed_when_allowlist_is_empty(tmp_path):
    async def check():
        sent = []
        client = httpx.AsyncClient(transport=_make_mock_transport(sent))
        agent_loop, store, llm, voice = _fake_deps()
        bridge = TelegramBridge(
            agent_loop=agent_loop,
            memory_store=store,
            token="123456:SECRET_TOKEN",
            allowed_users="",
            diary_dir=tmp_path / "diary",
            http_client=client,
        )
        try:
            assert bridge.is_configured() is False
            assert await bridge.start() is False
            assert bridge.status()["running"] is False

            # Even direct handle_update refuses and leaks NOTHING
            res = await bridge.handle_update(_update(99999, "/status"))
            assert res == {"handled": False, "reason": "empty_allowlist"}
            assert bridge.status()["rejected_updates"] == 1
            agent_loop.handle_message.assert_not_awaited()
            store.get_core_memory.assert_not_awaited()
            assert sent == []
        finally:
            await client.aclose()

    asyncio.run(check())


def test_unauthorized_user_and_group_chat_are_rejected(tmp_path):
    async def check():
        sent = []
        client = httpx.AsyncClient(transport=_make_mock_transport(sent))
        agent_loop, store, llm, voice = _fake_deps()
        bridge = TelegramBridge(
            agent_loop=agent_loop,
            memory_store=store,
            token="123456:SECRET_TOKEN",
            allowed_users="1001",
            diary_dir=tmp_path / "diary",
            http_client=client,
        )
        try:
            # Stranger -> rejected
            r1 = await bridge.handle_update(_update(2002, "Расскажи секреты"))
            assert r1 == {"handled": False, "reason": "unauthorized"}

            # Allowed user inside a group chat -> rejected to prevent memory leaks
            r2 = await bridge.handle_update(
                _update(1001, "/diary", chat_id=-100500, chat_type="supergroup")
            )
            assert r2 == {"handled": False, "reason": "non_private_chat"}

            assert bridge.status()["rejected_updates"] == 2
            agent_loop.handle_message.assert_not_awaited()
            assert sent == []
        finally:
            await client.aclose()

    asyncio.run(check())


def test_all_commands_and_regular_chat_routing(tmp_path):
    async def check():
        now = datetime(2026, 11, 24, 14, 0, tzinfo=timezone.utc)
        diary_dir = tmp_path / "diary"
        diary_dir.mkdir(parents=True, exist_ok=True)
        (diary_dir / "2026-11-23.md").write_text("Вчерашняя запись", encoding="utf-8")
        (diary_dir / "2026-11-24.md").write_text("# Дневник\nСегодня отличный день!", encoding="utf-8")

        reminders = ReminderStore(tmp_path / "rem.db")
        await reminders.initialize()

        sent = []
        client = httpx.AsyncClient(transport=_make_mock_transport(sent))
        agent_loop, store, llm, voice = _fake_deps()
        mood = MoodEngine(now_fn=lambda: now)

        bridge = TelegramBridge(
            agent_loop=agent_loop,
            memory_store=store,
            token="123456:SECRET_TOKEN",
            allowed_users="1001",
            mood_engine=mood,
            reminder_store=reminders,
            voice_service=voice,
            llm_client=llm,
            diary_dir=diary_dir,
            http_client=client,
            now_fn=lambda: now,
        )
        try:
            # /start
            r_start = await bridge.handle_update(_update(1001, "/start"))
            assert r_start["handled"] is True and r_start["command"] == "/start"
            assert "Макс" in r_start["reply"]

            # /remind (relative time) + /remind (undated)
            r_rem1 = await bridge.handle_update(_update(1001, "/remind через 30м Выпить чай"))
            assert "Выпить чай" in r_rem1["reply"]
            assert "2026-11-24T14:30:00+00:00" in r_rem1["reply"]

            r_rem2 = await bridge.handle_update(_update(1001, "/remind Купить кофе"))
            assert "Купить кофе" in r_rem2["reply"]

            # /reminders
            r_list = await bridge.handle_update(_update(1001, "/reminders"))
            assert "Выпить чай" in r_list["reply"]
            assert "Купить кофе" in r_list["reply"]

            # /status
            r_status = await bridge.handle_update(_update(1001, "/status@monika_bot"))
            assert "1520.5" in r_status["reply"]
            assert "deepseek-v4.1-flash-1017-kinetic" in r_status["reply"]
            assert "Активных напоминаний: 2" in r_status["reply"]
            assert mood.derive_label(now=now) in r_status["reply"]

            # /thought
            r_thought = await bridge.handle_update(_update(1001, "/thought"))
            agent_loop.generate_proactive_thought.assert_awaited_once_with(location="telegram")
            assert "летит время" in r_thought["reply"]

            # /diary (picks newest 2026-11-24.md)
            r_diary = await bridge.handle_update(_update(1001, "/diary"))
            assert "2026-11-24.md" in r_diary["reply"]
            assert "Сегодня отличный день!" in r_diary["reply"]

            # /silent toggles VoiceService silent_mode
            assert voice.silent_mode is False
            r_s1 = await bridge.handle_update(_update(1001, "/silent"))
            assert voice.silent_mode is True
            assert "включён" in r_s1["reply"]
            r_s2 = await bridge.handle_update(_update(1001, "/silent"))
            assert voice.silent_mode is False
            assert "выключен" in r_s2["reply"]

            # Regular text -> routes through agent_loop.handle_message(..., location="telegram")
            r_chat = await bridge.handle_update(_update(1001, "Как твои дела, Моника?"))
            agent_loop.handle_message.assert_awaited_once_with(
                message="Как твои дела, Моника?",
                location="telegram",
            )
            assert r_chat["command"] is None
            assert "Рада слышать тебя" in r_chat["reply"]

            # Verify every reply was sent via Telegram sendMessage
            send_calls = [p for m, p in sent if m == "sendMessage"]
            assert len(send_calls) == 10
        finally:
            await reminders.close()
            await client.aclose()

    asyncio.run(check())


def test_polling_offset_and_due_reminder_notifications(tmp_path):
    async def check():
        now = datetime(2026, 11, 24, 15, 0, tzinfo=timezone.utc)
        reminders = ReminderStore(tmp_path / "notify.db")
        await reminders.initialize()
        await reminders.add("Проверить духовку", due_at=now - timedelta(minutes=5), source="telegram")
        await reminders.add("Будущее дело", due_at=now + timedelta(hours=2), source="telegram")

        sent = []
        updates_batch = [[_update(1001, "Привет из телефона!", update_id=41)]]
        client = httpx.AsyncClient(transport=_make_mock_transport(sent, updates_queue=updates_batch))
        agent_loop, store, llm, voice = _fake_deps()

        bridge = TelegramBridge(
            agent_loop=agent_loop,
            memory_store=store,
            token="123456:SECRET_TOKEN",
            allowed_users="1001, 1002",
            reminder_store=reminders,
            diary_dir=tmp_path / "diary",
            poll_timeout=0,
            poll_interval=0.05,
            http_client=client,
            now_fn=lambda: now,
        )
        try:
            outcomes = await bridge.poll_once()
            assert len(outcomes) == 1
            assert outcomes[0]["handled"] is True
            assert bridge._offset == 42

            # Push due reminders once to both allowed users
            sent.clear()
            count1 = await bridge.send_reminder_notifications(now=now)
            assert count1 == 1
            pushed_chats = [p["chat_id"] for m, p in sent if m == "sendMessage"]
            assert pushed_chats == [1001, 1002]
            assert "Проверить духовку" in sent[0][1]["text"]

            # Second call does NOT re-send already notified reminder
            sent.clear()
            count2 = await bridge.send_reminder_notifications(now=now)
            assert count2 == 0
            assert sent == []

            # Start & gracefully stop background polling
            assert await bridge.start() is True
            await asyncio.sleep(0.08)
            assert bridge.status()["running"] is True
            await bridge.stop()
            assert bridge.status()["running"] is False
        finally:
            await reminders.close()
            await client.aclose()

    asyncio.run(check())


def test_token_is_redacted_from_errors_and_router_status(tmp_path):
    secret_token = "999888:TOP_SECRET_BOT_KEY"

    def failing_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"Failed connecting to https://api.telegram.org/bot{secret_token}/getUpdates")

    client = httpx.AsyncClient(transport=httpx.MockTransport(failing_handler))
    agent_loop, store, llm, voice = _fake_deps()
    bridge = TelegramBridge(
        agent_loop=agent_loop,
        memory_store=store,
        token=secret_token,
        allowed_users="1001",
        diary_dir=tmp_path / "diary",
        http_client=client,
    )

    async def trigger_error():
        try:
            await bridge.poll_once()
        except RuntimeError as exc:
            assert secret_token not in str(exc)
            assert "<redacted>" in str(exc)
        finally:
            await client.aclose()

    asyncio.run(trigger_error())

    state = {"bridge": bridge}
    app = FastAPI()
    app.include_router(telegram_router(lambda: state["bridge"]))

    with TestClient(app) as tc:
        resp = tc.get("/api/bridges/telegram/status")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert body["configured"] is True
        assert body["fail_closed"] is True
        assert body["allowed_users_count"] == 1
        assert secret_token not in json.dumps(body)
        assert "1001" not in json.dumps(body)

        # Disabled bridge still returns clean status dict
        state["bridge"] = None
        resp_disabled = tc.get("/api/bridges/telegram/status")
        assert resp_disabled.status_code == 200
        assert resp_disabled.json()["status"] == "disabled"
        assert resp_disabled.json()["configured"] is False


def test_env_loading_chunking_async_silent_and_error_isolation(monkeypatch, tmp_path):
    monkeypatch.setenv("MONIKA_TELEGRAM_TOKEN", "777:ENV_TOKEN")
    monkeypatch.setenv("MONIKA_TELEGRAM_ALLOWED_USERS", "5555")

    class VoiceWithMethod:
        def __init__(self):
            self.silent_mode = False
            self.calls = []

        async def set_silent_mode(self, enabled: bool):
            self.calls.append(enabled)
            self.silent_mode = enabled

    async def check():
        sent = []
        updates_batch = [
            [
                _update(5555, "сбойное сообщение", update_id=10),
                _update(5555, "длинное сообщение", update_id=11),
                _update(5555, "/silent", update_id=12),
            ]
        ]
        client = httpx.AsyncClient(transport=_make_mock_transport(sent, updates_queue=updates_batch))
        agent_loop, store, llm, _ = _fake_deps()
        agent_loop.handle_message.side_effect = [
            RuntimeError("temporary LLM error"),
            {"response": "A" * 9000},
        ]
        voice = VoiceWithMethod()

        bridge = TelegramBridge(
            agent_loop=agent_loop,
            memory_store=store,
            voice_service=voice,
            diary_dir=tmp_path / "diary",
            poll_timeout=0,
            http_client=client,
        )
        try:
            assert bridge.is_configured() is True
            assert bridge.allowed_users == frozenset({5555})

            outcomes = await bridge.poll_once()
            assert len(outcomes) == 3
            assert outcomes[0]["handled"] is False and outcomes[0]["reason"] == "handler_error"
            assert outcomes[1]["handled"] is True
            assert outcomes[2]["handled"] is True and outcomes[2]["command"] == "/silent"
            assert voice.calls == [True]
            assert bridge._offset == 13

            send_texts = [p["text"] for m, p in sent if m == "sendMessage"]
            # 9000 chars split into 3 chunks (<= 4000 each) + 1 /silent confirmation
            assert len(send_texts) == 4
            assert all(len(t) <= 4000 for t in send_texts)
        finally:
            await client.aclose()

    asyncio.run(check())
