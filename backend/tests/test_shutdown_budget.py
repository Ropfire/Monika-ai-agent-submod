"""Shutdown must bound how long a hung extraction can block process exit."""
import asyncio
import time
from unittest.mock import AsyncMock

from backend.agent.loop import AgentLoop
from backend.memory.models import CoreMemoryBlock


def make_loop(consolidator):
    store = AsyncMock()
    store.get_core_memory.return_value = CoreMemoryBlock(player_name="Аня", affection_level=1234)
    store.get_tier0_digest.return_value = ""
    store.recall_facts.return_value = []
    store.get_recent_episodes.return_value = []
    store.record_episode.return_value = "ep"
    llm = AsyncMock()
    llm.generate.return_value = "[e:1eua] Ответ."
    return AgentLoop(store, llm, consolidator=consolidator)


def test_shutdown_cancels_hung_extraction_within_budget():
    async def hang(**kwargs):
        await asyncio.sleep(30)

    loop = make_loop(AsyncMock())
    loop.consolidator.process_turn.side_effect = hang
    loop.shutdown_timeout = 0.05

    async def check():
        await loop.handle_message("Привет")
        started = time.perf_counter()
        await loop.shutdown()
        elapsed = time.perf_counter() - started
        # Give the cancelled task a tick to settle before the loop closes.
        await asyncio.sleep(0)
        return elapsed

    elapsed = asyncio.run(check())
    assert elapsed < 2.0, "shutdown waited longer than its budget"


def test_shutdown_waits_for_quick_extraction():
    completed = []

    async def quick(**kwargs):
        await asyncio.sleep(0.01)
        completed.append(True)

    loop = make_loop(AsyncMock())
    loop.consolidator.process_turn.side_effect = quick

    async def check():
        await loop.handle_message("Привет")
        await loop.shutdown()

    asyncio.run(check())
    assert completed == [True]


def test_shutdown_without_pending_tasks_is_noop():
    loop = make_loop(AsyncMock())
    asyncio.run(loop.shutdown())
    assert loop._background_tasks == set()
