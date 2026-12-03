"""Bounded tool loop: validated calls, budget limit, graceful fallback."""
import asyncio
from unittest.mock import AsyncMock, MagicMock

from backend.agent.loop import AgentLoop
from backend.memory.models import CoreMemoryBlock


def make_loop(tool_registry=None):
    core = CoreMemoryBlock(player_name="Аня", affection_level=1234)
    store = AsyncMock()
    store.get_core_memory.return_value = core
    store.get_tier0_digest.return_value = ""
    store.recall_facts.return_value = []
    store.get_recent_episodes.return_value = []
    store.record_episode.return_value = "ep"
    llm = AsyncMock()
    llm.generate.return_value = "[e:1eua] Ответ."
    llm.generate_with_tools = AsyncMock(return_value={"content": "", "tool_calls": []})
    return AgentLoop(store, llm, consolidator=AsyncMock(), tool_registry=tool_registry), llm


def make_registry(specs=None):
    """specs() is synchronous in production; only execute() is async."""
    registry = MagicMock()
    registry.specs.return_value = specs or []
    registry.execute = AsyncMock(return_value={"ok": True})
    return registry


def tool_call(name, args):
    return {"id": "call-1", "function": {"name": name, "arguments": args}}


def test_tools_disabled_keeps_plain_generation():
    registry = make_registry()
    loop, llm = make_loop(tool_registry=registry)
    asyncio.run(loop.handle_message("Привет"))
    llm.generate.assert_awaited()
    llm.generate_with_tools.assert_not_awaited()


def test_enabled_tools_answer_after_tool_result():
    registry = make_registry([{"type": "function", "function": {"name": "system_info"}}])
    registry.execute.return_value = {"local_time": "12:00"}
    loop, llm = make_loop(tool_registry=registry)
    llm.generate_with_tools = AsyncMock(side_effect=[
        {"content": "", "tool_calls": [tool_call("system_info", "{}")]},
        {"content": "[e:1eua] Сейчас полдень, милый.", "tool_calls": []},
    ])

    async def check():
        result = await loop.handle_message("Который час?", context={"use_tools": True})
        await loop.shutdown()
        return result

    result = asyncio.run(check())
    assert "полдень" in result["response"]
    registry.execute.assert_awaited_once_with("system_info", {})


def test_tool_errors_are_reported_and_fall_back():
    registry = make_registry()
    registry.execute.side_effect = RuntimeError("запрещено")
    loop, llm = make_loop(tool_registry=registry)
    llm.generate_with_tools = AsyncMock(return_value={
        "content": "", "tool_calls": [tool_call("run_python", {"code": "x"})]
    })
    llm.generate.return_value = "[e:1eua] Просто побудем вместе."

    async def check():
        result = await loop.handle_message("Сделай что-нибудь", context={"use_tools": True})
        await loop.shutdown()
        return result

    result = asyncio.run(check())
    assert "вместе" in result["response"]
    # The loop is bounded: tool rounds stop, then a plain answer is produced.
    assert llm.generate_with_tools.await_count == 3


def test_invalid_json_arguments_do_not_execute():
    registry = make_registry()
    loop, llm = make_loop(tool_registry=registry)
    llm.generate_with_tools = AsyncMock(return_value={
        "content": "", "tool_calls": [tool_call("read_file", "not json")],
    })
    llm.generate.return_value = "[e:1eua] Ничего не нашла."

    async def check():
        await loop.handle_message("Прочитай", context={"use_tools": True})
        await loop.shutdown()

    asyncio.run(check())
    registry.execute.assert_not_awaited()
