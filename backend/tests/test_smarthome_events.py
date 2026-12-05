"""Tests for HAEventRouter (cooldown, noise filter, MAS/Telegram routing), ProactiveDeliveryManager & /home."""
import asyncio
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

from backend.bridges.telegram_bot import TelegramBridge
from backend.smarthome.acl import HAAccessPolicy
from backend.smarthome.delivery import ProactiveDeliveryManager, simplify_for_spoken_delivery
from backend.smarthome.events import HAEventRouter


def test_proactive_delivery_coalesce_priority_and_playback_gate():
    voice = MagicMock(is_playing=True)
    mgr = ProactiveDeliveryManager(voice_service=voice)

    mgr.enqueue("Старое событие датчика", priority=5, coalesce_key="temp:1", now_mono=100.0)
    mgr.enqueue("Новое событие датчика", priority=5, coalesce_key="temp:1", now_mono=105.0)
    mgr.enqueue("Срочный возврат домой", priority=9, coalesce_key="person:egor", now_mono=106.0)
    assert mgr.pending_count(now_mono=106.0) == 2

    # Blocked while TTS playback is busy
    assert mgr.pop_ready(now_mono=107.0) is None
    voice.is_playing = False

    first = mgr.pop_ready(now_mono=108.0)
    second = mgr.pop_ready(now_mono=109.0)
    assert first is not None and "возврат" in first["summary"].lower()
    assert second is not None and "Новое событие" in second["summary"]

    spoken = simplify_for_spoken_delivery("Смотри C:\\Users\\test\\secret.py и https://example.com/a?x=1 {done}")
    assert "C:\\" not in spoken and "https://" not in spoken and "{" not in spoken


def test_ha_event_router_routes_mas_vs_telegram_and_cooldown():
    async def _run():
        acl = HAAccessPolicy(default_policy="allow_all")
        pc_state = {"active": True}

        class FakePerception:
            def latest_text(self):
                return "VS Code" if pc_state["active"] else ""

            def latest(self):
                return {"idle_seconds": 5.0 if pc_state["active"] else 600.0, "os_presence": "active"}

        tg = MagicMock()
        tg.is_configured.return_value = True
        tg.send_proactive_message = AsyncMock(return_value=1)

        router = HAEventRouter(
            acl=acl,
            perception_provider=lambda: FakePerception(),
            telegram_provider=lambda: tg,
            cooldown_seconds=1800,
            now_dt_fn=lambda: datetime(2026, 12, 4, 2, 30),  # 02:30 night
        )

        # Noisy unavailable flap, power tick & hardware GPU/CPU temperatures ignored
        assert await router.handle_state_changed("light.desk", {"state": "unavailable"}, {"state": "on"}, now_mono=100.0) is None
        assert await router.handle_state_changed("sensor.desk_power", {"state": "10"}, {"state": "85"}, now_mono=100.0) is None
        assert await router.handle_state_changed(
            "sensor.pk_gpu_temperatura",
            {"state": "48.0"},
            {"state": "52.1", "attributes": {"friendly_name": "ПК GPU Температура", "device_class": "temperature"}},
            now_mono=100.0,
        ) is None
        assert await router.handle_state_changed(
            "sensor.system_monitor_processor_temperature",
            {"state": "49.0"},
            {"state": "54.2", "attributes": {"friendly_name": "System Monitor Температура процессора", "device_class": "temperature"}},
            now_mono=100.0,
        ) is None

        # Player at PC -> routes presence to MAS queue
        r1 = await router.handle_state_changed(
            "person.egor",
            {"state": "not_home"},
            {"state": "home", "attributes": {"friendly_name": "Егор"}},
            now_mono=200.0,
        )
        assert r1["channel"] == "mas"
        mas_ev = router.consume_mas_event(now_mono=201.0)
        assert mas_ev is not None and "Егор" in mas_ev["summary"]

        # Same person event within 30 min hits cooldown
        r_cd = await router.handle_state_changed(
            "person.egor",
            {"state": "home"},
            {"state": "not_home", "attributes": {"friendly_name": "Егор"}},
            now_mono=500.0,
        )
        assert r_cd["routed"] is False and r_cd["reason"] == "cooldown"

        # Player away/idle -> night light routes directly to Telegram
        pc_state["active"] = False
        r2 = await router.handle_state_changed(
            "light.kitchen",
            {"state": "off"},
            {"state": "on", "attributes": {"friendly_name": "Свет на кухне"}},
            now_mono=600.0,
        )
        assert r2["channel"] == "telegram"
        tg.send_proactive_message.assert_awaited_once()

    asyncio.run(_run())


def test_telegram_home_command_and_proactive_push(tmp_path):
    async def _run():
        fake_sh = MagicMock()
        fake_sh.enabled = True
        fake_sh.prompt_block.return_value = "=== СОСТОЯНИЕ УМНОГО ДОМА ===\n- Дома: Егор: home"

        bridge = TelegramBridge(
            agent_loop=MagicMock(),
            memory_store=MagicMock(),
            token="12345:TEST_TOKEN",
            allowed_users="111222",
            smarthome_service=fake_sh,
            diary_dir=tmp_path,
        )
        bridge.send_message = AsyncMock(return_value=[{"ok": True}])

        reply, cmd = await bridge._handle_command("/home")
        assert cmd == "/home"
        assert "Егор: home" in reply

        sent = await bridge.send_proactive_message("С возвращением домой!")
        assert sent == 1
        bridge.send_message.assert_awaited_once_with(111222, "С возвращением домой!")

    asyncio.run(_run())
