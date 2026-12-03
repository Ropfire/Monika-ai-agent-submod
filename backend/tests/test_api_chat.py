"""HTTP-level regression: profile defaults, idempotent retries, tool listing."""
import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

import backend.main as main
from backend.agent.loop import AgentLoop
from backend.agent.idempotency import RequestDeduplicator
from backend.memory.models import CoreMemoryBlock


def build_loop(core):
    store = AsyncMock()
    store.get_core_memory.return_value = core
    store.get_tier0_digest.return_value = ""
    store.recall_facts.return_value = []
    store.get_recent_episodes.return_value = []
    store.get_recent_proactive_topics.return_value = []
    store.record_proactive_topic.return_value = "pt-1"
    store.record_episode.return_value = "ep-1"
    llm = AsyncMock()
    llm.generate.return_value = "[e:1eua] Привет, милый!"
    registry = MagicMock()
    registry.specs.return_value = []
    registry.execute = AsyncMock(return_value={"ok": True})
    registry.names = ["read_file"]
    registry.describe.return_value = [{"name": "read_file", "description": "d", "allowed": True}]
    loop = AgentLoop(store, llm, consolidator=AsyncMock(), tool_registry=registry)
    return loop, llm, store


@pytest.fixture
def client(monkeypatch, tmp_path):
    from backend.memory.sqlite_store import SQLiteMemoryStore

    core = CoreMemoryBlock(
        player_name="Аня", affection_level=1234,
        key_relationship_facts=["Первый поцелуй — 12.02.2021"],
    )
    store = SQLiteMemoryStore(str(tmp_path / "api.db"), str(tmp_path / "diary"))
    asyncio.run(store.initialize())
    asyncio.run(store.update_core_memory(core))

    loop, llm, fake_store = build_loop(core)
    monkeypatch.setattr(main, "agent_loop", loop)
    monkeypatch.setattr(main, "memory_store", store)
    monkeypatch.setattr(main, "request_deduplicator", RequestDeduplicator())
    # Фоновый сбор телеметрии привязан к loop lifespan и здесь не нужен.
    monkeypatch.setattr(main.config.perception, "enabled", False)
    try:
        with TestClient(main.app) as test_client:
            test_client.loop = loop
            test_client.llm = llm
            test_client.store = store
            yield test_client
    finally:
        asyncio.run(loop.shutdown())
        asyncio.run(store.close())


def test_chat_uses_saved_profile_and_safe_actions(client):
    response = client.post("/api/chat", json={"message": "Привет!"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["response"]
    kwargs = client.loop.consolidator.process_turn.call_args.kwargs
    assert kwargs["player_name"] == "Аня"
    assert kwargs["affection"] == 1234


def test_retry_with_same_request_id_generates_once(client):
    body = {"message": "Как дела?", "request_id": "turn-42"}
    first = client.post("/api/chat", json=body)
    second = client.post("/api/chat", json=body)
    assert first.status_code == second.status_code == 200
    assert first.json()["response"] == second.json()["response"]
    assert client.llm.generate.await_count == 1


def test_unknown_actions_are_not_forwarded(client):
    client.llm.generate.return_value = "[e:1eua] Держи! [action:run_shell] [action:weather:acid] [action:kiss]"
    payload = client.post("/api/chat", json={"message": "Сделай"}).json()
    assert payload["actions"] == ["kiss"]


def test_tools_endpoint_lists_registry(client):
    response = client.get("/api/tools")
    assert response.status_code == 200
    assert response.json()["count"] == 1
    assert response.json()["tools"][0]["name"] == "read_file"


@pytest.mark.parametrize("method", ["get", "post"])
def test_proactive_endpoint_uses_free_generation(client, method):
    client.llm.generate.return_value = "[e:1wuo] Почему карты устроены именно так? [trigger:input:ask]"
    response = getattr(client, method)("/api/proactive")
    assert response.status_code == 200
    payload = response.json()
    assert payload["await_input"] is True
    assert payload["segments"]
    assert "карты" in payload["response"]
    client.loop.store.get_suggested_topics.assert_not_awaited()
    messages = client.llm.generate.await_args.args[0]
    assert "Самостоятельно придумай конкретную тему" in messages[0]["content"]


@pytest.mark.parametrize("path", ["/api/chat", "/api/proactive"])
@pytest.mark.parametrize("paired", [False, True])
def test_embedded_telemetry_requires_authorization(client, monkeypatch, path, paired):
    token = "test-only-pairing-token-01234567890123456789"
    monkeypatch.setenv("MONIKA_TELEMETRY_TOKEN", token)
    perception = MagicMock()
    perception.accept_snapshot = AsyncMock()
    perception.prompt_block.return_value = ""
    client.loop.perception = perception
    body = {"message": "Привет", "context": {
        "client_telemetry": {"window": {"title": "editor", "process": "code.exe"}},
        "use_tools": False,
    }}
    headers = {"Authorization": "Bearer " + token} if paired else {}
    response = client.post(path, json=body, headers=headers)
    assert response.status_code == 200
    assert perception.accept_snapshot.await_count == int(paired)


def test_chat_rejects_empty_message(client):
    assert client.post("/api/chat", json={}).status_code == 422
