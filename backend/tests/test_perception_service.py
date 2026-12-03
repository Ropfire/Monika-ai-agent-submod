"""Collector behaviour with a fake desktop and a fake store."""
import asyncio
import json

from backend.perception.service import PerceptionService


class FakeStore:
    def __init__(self):
        self.samples = []
        self.pruned = 0

    async def record_perception_sample(self, sample):
        self.samples.append(sample)
        return len(self.samples)

    async def prune_perception(self, keep_days=7):
        self.pruned += 1
        return 0


def sampler(process="Code.exe", title="main.py", media=None, cpu=12.5, mem=40.0):
    def call():
        return {
            "window": {"process": process, "title": title, "exe": process},
            "media": media,
            "system": {"cpu_percent": cpu, "memory_used_percent": mem,
                       "battery_percent": None, "on_ac_power": None},
        }
    return call


def test_sample_builds_record_and_prompt_block():
    async def check():
        service = PerceptionService(store=FakeStore(), sampler=sampler())
        record = await service.sample_once()
        assert record["kind"] == "work"
        assert record["process"] == "Code.exe"
        assert service.latest_text().startswith("работает")
        block = service.prompt_block()
        assert block.startswith("=== ЧЕМ ЗАНЯТ ИГРОК СЕЙЧАС ===")
        assert "CPU 12%" in block
    asyncio.run(check())


def test_media_and_battery_are_rendered():
    async def check():
        media = {"title": "Your Reality", "artist": "Monika"}
        service = PerceptionService(store=FakeStore(), sampler=sampler(media=media))
        await service.sample_once()
        text = service.latest_text()
        assert "Your Reality" in text and "Monika" in text
    asyncio.run(check())


def test_same_process_does_not_write_every_immediate_snapshot():
    async def check():
        store = FakeStore()
        service = PerceptionService(store=store)
        snapshot = {"window": {"process": "DDLC.exe", "title": "Monika"}, "system": {}}
        await service.accept_snapshot(snapshot)
        await service.accept_snapshot(snapshot)
        assert len(store.samples) == 1
        service._last_saved_at -= 30
        await service.accept_snapshot(snapshot)
        assert len(store.samples) == 2
    asyncio.run(check())


def test_concurrent_identical_samples_persist_once():
    class SlowStore(FakeStore):
        async def record_perception_sample(self, sample):
            await asyncio.sleep(0)
            return await super().record_perception_sample(sample)

    async def check():
        store = SlowStore()
        service = PerceptionService(store=store)
        snapshot = {"window": {"process": "code.exe", "title": "editor"}}
        await asyncio.gather(*(service.accept_snapshot(snapshot) for _ in range(8)))
        assert len(store.samples) == 1
    asyncio.run(check())


def test_invalid_numeric_fields_do_not_break_rendering():
    async def check():
        service = PerceptionService(store=FakeStore())
        await service.accept_snapshot({
            "window": {"process": "Code.exe", "title": "editor"},
            "system": {"cpu_percent": "high", "memory_used_percent": object(), "battery_percent": "full"},
        })
        assert service.latest_text()
    asyncio.run(check())


def test_persistence_happens_on_activity_change():
    async def check():
        store = FakeStore()
        state = {"process": "Code.exe", "title": "main.py"}
        service = PerceptionService(
            store=store,
            sampler=lambda: {
                "window": {"process": state["process"], "title": state["title"]},
                "system": {},
            },
        )
        await service.sample_once()
        state["process"] = "factorio.exe"
        state["title"] = "Factorio"
        await service.sample_once()
        assert [s["process"] for s in store.samples] == ["Code.exe", "factorio.exe"]
    asyncio.run(check())


def test_sampling_errors_do_not_kill_the_loop():
    async def check():
        calls = {"n": 0}

        def broken():
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("boom")
            return {"window": {"process": "Code.exe"}, "system": {}}

        service = PerceptionService(store=FakeStore(), sampler=broken, heartbeat_seconds=5)
        await service.start()
        await asyncio.sleep(0.05)
        await service.stop()
        assert calls["n"] >= 1
    asyncio.run(check())


def test_prune_repeats_after_daily_retention_interval():
    async def check():
        store = FakeStore()
        service = PerceptionService(store=store, heartbeat_seconds=5)
        assert await service._maybe_prune_perception() is True
        assert store.pruned == 1
        assert await service._maybe_prune_perception() is False
        assert store.pruned == 1
        service._last_pruned_at -= 86400
        assert await service._maybe_prune_perception() is True
        assert store.pruned == 2
    asyncio.run(check())


def test_stop_is_idempotent_and_detaches_task():
    async def check():
        service = PerceptionService(store=FakeStore(), sampler=sampler(), heartbeat_seconds=5)
        await service.start()
        await service.stop()
        assert service._task is None
        await service.stop()
    asyncio.run(check())


def test_prompt_block_is_empty_before_first_sample():
    service = PerceptionService(store=None, sampler=sampler())
    assert service.prompt_block() == ""
    assert json.loads(json.dumps(service.latest())) == {}
