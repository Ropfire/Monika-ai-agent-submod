"""Retries of the same turn must not generate twice or duplicate memory writes."""
import asyncio

from backend.agent.idempotency import RequestDeduplicator


def test_same_request_id_runs_once():
    calls = []

    async def factory():
        calls.append(1)
        await asyncio.sleep(0.05)
        return {"response": "один ответ"}

    async def check():
        dedup = RequestDeduplicator()
        first, second = await asyncio.gather(
            dedup.run("turn-1", factory),
            dedup.run("turn-1", factory),
        )
        assert first == second == {"response": "один ответ"}
    asyncio.run(check())
    assert len(calls) == 1


def test_completed_request_is_replayed_from_cache():
    calls = []

    async def factory():
        calls.append(1)
        return {"response": "ответ"}

    async def check():
        dedup = RequestDeduplicator()
        await dedup.run("turn-2", factory)
        await dedup.run("turn-2", factory)
    asyncio.run(check())
    assert len(calls) == 1


def test_failed_request_can_be_retried():
    attempts = []

    async def factory():
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("backend failure")
        return {"response": "после сбоя"}

    async def check():
        dedup = RequestDeduplicator()
        try:
            await dedup.run("turn-3", factory)
        except RuntimeError:
            pass
        assert await dedup.run("turn-3", factory) == {"response": "после сбоя"}
    asyncio.run(check())
    assert len(attempts) == 2


def test_without_request_id_requests_are_independent():
    calls = []

    async def factory():
        calls.append(1)
        return {"response": "ответ"}

    async def check():
        dedup = RequestDeduplicator()
        await dedup.run(None, factory)
        await dedup.run(None, factory)
    asyncio.run(check())
    assert len(calls) == 2
