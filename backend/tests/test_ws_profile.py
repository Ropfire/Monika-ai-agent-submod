"""WebSocket path: profile must come from the message or memory, not a constant."""
import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

import backend.main as main
from backend.agent.loop import AgentLoop
from backend.memory.models import CoreMemoryBlock


@pytest.fixture
def ws_client(monkeypatch, tmp_path):
    from backend.memory.sqlite_store import SQLiteMemoryStore

    core = CoreMemoryBlock(
        player_name="Аня", affection_level=1234,
        key_relationship_facts=["Первый поцелуй — 12.02.2021"],
    )
    store = SQLiteMemoryStore(str(tmp_path / "ws.db"), str(tmp_path / "diary"))
    asyncio.run(store.initialize())
    asyncio.run(store.update_core_memory(core))

    fake_store = AsyncMock()
    fake_store.get_core_memory.return_value = core
    fake_store.get_tier0_digest.return_value = ""
    fake_store.recall_facts.return_value = []
    fake_store.get_recent_episodes.return_value = []
    fake_store.record_episode.return_value = "ep"
    fake_store.get_suggested_topics.return_value = []
    llm = AsyncMock()
    llm.generate.return_value = "[e:1eua] Я рядом."
    loop = AgentLoop(fake_store, llm, consolidator=AsyncMock())

    monkeypatch.setattr(main, "agent_loop", loop)
    monkeypatch.setattr(main, "memory_store", store)
    monkeypatch.setattr(main.config.perception, "enabled", False)
    try:
        with TestClient(main.app) as client:
            yield client, loop
    finally:
        asyncio.run(loop.shutdown())
        asyncio.run(store.close())


def test_ws_uses_profile_from_memory_when_omitted(ws_client):
    client, loop = ws_client
    with client.websocket_connect("/ws") as ws:
        init = ws.receive_json()
        assert init["status"] == "maica_connection_initiated"
        ws.send_json({"type": "query", "query": "Привет"})
        chunk = ws.receive_json()
        assert chunk["status"] == "maica_core_streaming_continue"
        ws.receive_json()  # loop finished marker

    kwargs = loop.consolidator.process_turn.call_args.kwargs
    assert kwargs["player_name"] == "Аня"
    assert kwargs["affection"] == 1234


def test_ws_auth_does_not_log_credentials(ws_client, caplog):
    client, _ = ws_client
    secret = "test-only-secret-prefix-0123456789"
    with caplog.at_level("INFO", logger="monika.server"):
        with client.websocket_connect("/ws") as ws:
            ws.receive_json()
            ws.send_json({"type": "auth", "access_token": secret})
            assert ws.receive_json()["status"] == "maica_connection_established"
    assert secret[:10] not in caplog.text


def test_ws_accepts_explicit_profile(ws_client):
    client, loop = ws_client
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "query", "query": "Привет", "player_name": "Егор", "affection": 0})
        ws.receive_json()
        ws.receive_json()

    kwargs = loop.consolidator.process_turn.call_args.kwargs
    assert kwargs["player_name"] == "Егор"
    assert kwargs["affection"] == 0


@pytest.mark.parametrize("kind", ["query", "proactive"])
def test_ws_preserves_each_expression_segment(ws_client, kind):
    client, loop = ws_client
    loop.llm.generate.return_value = "[e:1eua] Привет! [e:1hua] Ха-ха! [e:1ekc] Мне грустно."
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": kind, "query": "Привет" if kind == "query" else ""})
        chunks = []
        while True:
            message = ws.receive_json()
            if message["status"] == "maica_chat_loop_finished":
                break
            chunks.append(message["content"])
    assert len(chunks) == 3
    assert [chunk.split("]", 1)[0] + "]" for chunk in chunks] == ["[e:1eua]", "[e:1hua]", "[e:1ekc]"]
    assert all(chunk.endswith("\n\n") for chunk in chunks)

