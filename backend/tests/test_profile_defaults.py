"""Offline profile and latency regression tests; no SQLite or provider is opened."""
import asyncio
import time
from unittest.mock import AsyncMock

from backend.agent.loop import AgentLoop
from backend.memory.models import CoreMemoryBlock


def make_loop(consolidator=None):
    core = CoreMemoryBlock(player_name="Аня", affection_level=1234, affection_status="ENAMORED")
    store = AsyncMock()
    store.get_core_memory.return_value = core
    store.get_tier0_digest.return_value = ""
    store.recall_facts.return_value = []
    store.get_recent_episodes.return_value = []
    store.get_suggested_topics.return_value = []
    store.record_episode.return_value = "episode-test"
    llm = AsyncMock()
    llm.generate.return_value = "[e:1eua] Привет, я рядом с тобой!"
    return AgentLoop(store, llm, consolidator=consolidator or AsyncMock())


def test_missing_chat_metadata_uses_saved_profile():
    loop = make_loop()

    async def check():
        await loop.handle_message("Привет")
        await loop.shutdown()

    asyncio.run(check())
    kwargs = loop.consolidator.process_turn.call_args.kwargs
    assert kwargs["player_name"] == "Аня"
    assert kwargs["affection"] == 1234
    prompt = loop.llm.generate.call_args.args[0][0]["content"]
    assert "Аня" in prompt
    assert "1234.0" in prompt


def test_explicit_zero_affection_is_not_replaced():
    loop = make_loop()

    async def check():
        await loop.handle_message("Привет", affection=0)
        await loop.shutdown()

    asyncio.run(check())
    assert loop.consolidator.process_turn.call_args.kwargs["affection"] == 0


def test_proactive_uses_saved_profile_instead_of_hardcoded_player():
    loop = make_loop()
    asyncio.run(loop.generate_proactive_thought())
    prompt = loop.llm.generate.call_args.args[0][0]["content"]
    assert "Имя игрока: Аня" in prompt
    assert "1234.0" in prompt


def test_slow_extraction_does_not_delay_reply():
    async def slow_turn(**kwargs):
        await asyncio.sleep(2)

    loop = make_loop(consolidator=AsyncMock())
    loop.consolidator.process_turn.side_effect = slow_turn

    async def check():
        started = time.perf_counter()
        await loop.handle_message("Привет")
        elapsed = time.perf_counter() - started
        assert loop._background_tasks, "extraction should still be running"
        await loop.shutdown()
        return elapsed

    assert asyncio.run(check()) < 1.0
