"""Telemetry reaches the prompt, and only when perception is enabled."""
import asyncio
from unittest.mock import AsyncMock

from backend.agent.loop import AgentLoop
from backend.agent.prompts import format_monika_prompt, format_proactive_prompt
from backend.memory.models import CoreMemoryBlock


BLOCK = "=== ЧЕМ ЗАНЯТ ИГРОК СЕЙЧАС ===\n- работает в «main.py»; нагрузка: CPU 12%, память 40%"


def test_chat_prompt_includes_system_context():
    prompt = format_monika_prompt(
        player_name="Егор", affection=1234, core_memory=CoreMemoryBlock(),
        relevant_facts=[], history=[], tier0_digest="",
        system_context=BLOCK,
    )
    body = prompt[0]["content"]
    assert "ЧЕМ ЗАНЯТ ИГРОК" in body
    assert "CPU 12%" in body


def test_chat_prompt_without_context_has_no_block():
    prompt = format_monika_prompt(
        player_name="Егор", affection=1234, core_memory=CoreMemoryBlock(),
        relevant_facts=[], history=[],
    )
    assert "ЧЕМ ЗАНЯТ ИГРОК" not in prompt[0]["content"]


def test_proactive_prompt_includes_system_context():
    prompt = format_proactive_prompt(
        player_name="Егор", affection=1234, core_memory=CoreMemoryBlock(),
        relevant_facts=[], history=[], system_context=BLOCK,
    )
    assert "ЧЕМ ЗАНЯТ ИГРОК" in prompt[0]["content"]


class FakePerception:
    def __init__(self, text):
        self.text = text

    def prompt_block(self):
        return self.text


def make_loop(perception):
    store = AsyncMock()
    store.get_core_memory.return_value = CoreMemoryBlock(player_name="Егор", affection_level=1234)
    store.get_tier0_digest.return_value = ""
    store.recall_facts.return_value = []
    store.get_recent_episodes.return_value = []
    store.record_episode.return_value = "ep"
    llm = AsyncMock()
    llm.generate.return_value = "[e:1eua] Привет!"
    return AgentLoop(store, llm, consolidator=AsyncMock(), perception=perception), llm


def test_loop_injects_telemetry_into_request():
    loop, llm = make_loop(FakePerception(BLOCK))

    async def check():
        await loop.handle_message("Привет")
        await loop.shutdown()

    asyncio.run(check())
    messages = llm.generate.call_args.args[0]
    assert "ЧЕМ ЗАНЯТ ИГРОК" in messages[0]["content"]


def test_loop_survives_broken_perception():
    class Broken:
        def prompt_block(self):
            raise RuntimeError("telemetry down")

    loop, llm = make_loop(Broken())

    async def check():
        result = await loop.handle_message("Привет")
        await loop.shutdown()
        return result

    assert asyncio.run(check())["response"]
    assert "ЧЕМ ЗАНЯТ ИГРОК" not in llm.generate.call_args.args[0][0]["content"]
