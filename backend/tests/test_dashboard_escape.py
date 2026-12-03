"""Dashboard must embed the player name in JS context, not HTML-escaped text."""
import asyncio
import json

import backend.main as main
from backend.memory.models import CoreMemoryBlock


def test_dashboard_uses_js_safe_literal(monkeypatch):
    hostile = "О'Нил\\ \n <script>"

    class FakeStore:
        async def get_core_memory(self):
            return CoreMemoryBlock(player_name=hostile, affection_level=7916.85)

        async def get_recent_episodes(self, limit=10):
            return []

    monkeypatch.setattr(main, "memory_store", FakeStore())
    response = asyncio.run(main.dashboard())
    body = response.body.decode("utf-8") if hasattr(response, "body") else response

    expected = json.dumps(hostile, ensure_ascii=False).replace("<", "\\u003c")
    assert ("player_name: " + expected) in body
    # The HTML summary stays HTML-escaped and cannot open a tag.
    assert "&lt;script&gt;" in body
