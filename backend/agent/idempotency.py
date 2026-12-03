"""Idempotency for stateful chat requests retried by a network layer."""
import asyncio
from collections import OrderedDict
from typing import Any, Awaitable, Callable, Optional


class RequestDeduplicator:
    """
    One generation per request id.

    Ren'Py retries after a read timeout may reuse the same id, and a timed-out
    server call can still be running. Concurrent retries share the in-flight
    task instead of starting a second generation and a second memory write.
    """

    def __init__(self, max_completed: int = 128):
        self.max_completed = max_completed
        self._in_flight: dict = {}
        self._completed: "OrderedDict[str, Any]" = OrderedDict()
        self._lock = asyncio.Lock()

    async def run(self, request_id: Optional[str], factory: Callable[[], Awaitable[Any]]):
        if not request_id:
            return await factory()

        async with self._lock:
            task = self._in_flight.get(request_id)
            if task is None:
                if request_id in self._completed:
                    return self._completed[request_id]
                task = asyncio.create_task(factory())
                self._in_flight[request_id] = task

        try:
            result = await task
        except BaseException:
            async with self._lock:
                self._in_flight.pop(request_id, None)
            raise

        async with self._lock:
            self._in_flight.pop(request_id, None)
            self._completed[request_id] = result
            while len(self._completed) > self.max_completed:
                self._completed.popitem(last=False)
        return result
