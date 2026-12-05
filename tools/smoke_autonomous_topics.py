"""Live LLM smoke with an isolated SQLite store; never writes player memory.

Run from the workspace: backend/.venv/Scripts/python.exe tools/smoke_autonomous_topics.py
The configured provider receives only the synthetic profile and generated dialogue.
"""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.agent.llm_client import LLMClient
from backend.agent.loop import AgentLoop
from backend.memory.models import CoreMemoryBlock
from backend.memory.sqlite_store import SQLiteMemoryStore


async def main():
    with tempfile.TemporaryDirectory(prefix="autonomous-smoke-", dir=str(ROOT / "backend")) as tmp:
        store = SQLiteMemoryStore(str(Path(tmp) / "memory.db"), str(Path(tmp) / "diary"))
        await store.initialize()
        await store.update_core_memory(CoreMemoryBlock(player_name="Тестовый игрок", affection_level=100))
        loop = AgentLoop(store, LLMClient(), consolidator=AsyncMock())
        results = []
        try:
            for _ in range(3):
                result = await loop.generate_proactive_thought()
                assert result["response"] and "небольшие помехи в канале связи" not in result["response"], result["response"]
                assert result["segments"]
                results.append({"response": result["response"], "await_input": result["await_input"]})
            assert len({r["response"] for r in results}) == 3, "Duplicate generated replies"
            reply = await loop.handle_message("А как ты сама ответила бы на свой последний вопрос или развила эту мысль?")
            assert reply["response"] and "небольшие помехи в канале связи" not in reply["response"]
            episodes = await store.get_recent_episodes(limit=20)
            assert len(episodes) == 4
            print(json.dumps({"thoughts": results, "continuation": reply["response"], "episodes": len(episodes)}, ensure_ascii=False, indent=2))
        finally:
            await loop.shutdown()
            await store.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(main())
