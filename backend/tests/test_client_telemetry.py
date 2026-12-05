"""Gaming PC -> HTTP ingestion -> actual AgentLoop prompt, no model/network."""
import asyncio
from unittest.mock import AsyncMock

import httpx
from fastapi import FastAPI

from backend.perception.service import PerceptionService
from backend.perception.transport import telemetry_router
from backend.agent.loop import AgentLoop
from backend.memory.models import CoreMemoryBlock
from tools.local_telemetry import send_snapshot
import pytest

TOKEN = "test-only-token-012345678901234567890"


def test_client_sample_reaches_agent_loop_and_expires(monkeypatch):
    monkeypatch.setenv("MONIKA_TELEMETRY_TOKEN", TOKEN)

    async def check():
        store = AsyncMock()
        store.get_core_memory.return_value = CoreMemoryBlock()
        store.get_tier0_digest.return_value = ""
        store.recall_facts.return_value = []
        store.get_recent_episodes.return_value = []
        store.record_episode.return_value = "test-episode"
        sampler = AsyncMock(side_effect=AssertionError("server must not sample"))
        service = PerceptionService(store=store, sampler=sampler, source_mode="client")
        app = FastAPI()
        app.include_router(telemetry_router(lambda: service))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/api/perception/sample", json={
                "window": {"process": "factorio.exe", "title": "Factorio — gaming PC"},
                "system": {"cpu_percent": 42, "memory_used_percent": 60},
            }, headers={"Authorization": "Bearer " + TOKEN})
            assert response.status_code == 200
            llm = AsyncMock()
            llm.generate.return_value = "[e:1eua] Привет, я рядом!"
            loop = AgentLoop(store, llm, consolidator=AsyncMock(), perception=service)
            await loop.handle_message("Чем я занят?")
            await loop.shutdown()
            prompt = llm.generate.call_args.args[0][0]["content"]
            assert "Factorio — gaming PC" in prompt
            assert "CPU 42%" in prompt
            sampler.assert_not_called()
            store.record_perception_sample.assert_awaited_once()
            service._received_at -= 121
            assert service.prompt_block() == ""
    asyncio.run(check())


def test_telemetry_auth_validation_and_body_limit(monkeypatch):
    monkeypatch.setenv("MONIKA_TELEMETRY_TOKEN", TOKEN)

    async def check():
        service = PerceptionService(source_mode="client")
        app = FastAPI()
        app.include_router(telemetry_router(lambda: service))
        headers = {"Authorization": "Bearer " + TOKEN}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.post("/api/perception/sample", json={})).status_code == 401
            assert (await client.post("/api/perception/sample", headers=headers,
                                     json={"screenshot": "forbidden"})).status_code == 422
            assert (await client.post("/api/perception/sample", headers=headers,
                                     json={"system": {"cpu_percent": 101}})).status_code == 422
            assert (await client.post("/api/perception/sample", headers=headers,
                                     content=b"x" * 16385)).status_code == 413
            monkeypatch.delenv("MONIKA_TELEMETRY_TOKEN")
            assert (await client.post("/api/perception/sample", headers=headers, json={})).status_code == 503
    asyncio.run(check())


def test_remote_http_is_not_allowed():
    with pytest.raises(ValueError, match="HTTPS"):
        send_snapshot("http://example.com", TOKEN, {})


@pytest.mark.parametrize("method", ["handle_message", "generate_proactive_thought"])
def test_embedded_telemetry_rejects_invalid_snapshot(method):
    async def check():
        store = AsyncMock()
        store.get_core_memory.return_value = CoreMemoryBlock()
        store.get_tier0_digest.return_value = ""
        store.recall_facts.return_value = []
        store.get_recent_episodes.return_value = []
        store.get_recent_proactive_topics.return_value = []
        llm = AsyncMock()
        llm.generate.return_value = "[e:1eua] Я рядом!"
        service = PerceptionService(source_mode="client")
        await service.accept_snapshot({"window": {"title": "valid", "process": "code.exe"}})
        loop = AgentLoop(store, llm, consolidator=AsyncMock(), perception=service)
        kwargs = {"context": {"client_telemetry": {
            "window": {"title": "private" * 1000},
            "system": {"cpu_percent": 1000}, "screenshot": "forbidden"
        }}}
        if method == "handle_message":
            kwargs["message"] = "Привет"
        await getattr(loop, method)(**kwargs)
        await loop.shutdown()
        assert service.latest()["title"] == "valid"
        assert "private" not in llm.generate.call_args.args[0][0]["content"]
    asyncio.run(check())


@pytest.mark.parametrize(
    "peer, forwarded, expected_status",
    [
        ("192.168.0.9", None, 200),
        ("127.0.0.1", None, 200),
        ("8.8.8.8", None, 403),
        ("8.8.8.8", "192.168.0.9", 403),
        ("192.168.0.9", "8.8.8.8", 403),
    ],
)
def test_local_heartbeat_requires_direct_local_source(peer, forwarded, expected_status, monkeypatch):
    monkeypatch.setenv("MONIKA_TELEMETRY_TOKEN", TOKEN)
    async def check():
        service = PerceptionService(source_mode="client")
        service.accept_snapshot = AsyncMock(return_value={
            "timestamp": "2026-11-07T12:00:00+00:00", "kind": "work"
        })
        app = FastAPI()
        app.include_router(telemetry_router(lambda: service))
        headers = {"Authorization": "Bearer " + TOKEN}
        if forwarded:
            headers["x-forwarded-for"] = forwarded
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=(peer, 1234)), base_url="http://test"
        ) as client:
            response = await client.post("/api/perception/client-heartbeat", headers=headers, json={
                "window": {"title": "editor", "process": "code.exe"},
                "system": {"cpu_percent": 12, "memory_used_percent": 40},
            })
        assert response.status_code == expected_status
        assert service.accept_snapshot.await_count == (1 if expected_status == 200 else 0)
    asyncio.run(check())


@pytest.mark.parametrize("credential, expected", [(None, 401), ("Bearer wrong", 401), ("Bearer " + TOKEN, 200)])
def test_lan_heartbeat_requires_pairing_token(monkeypatch, credential, expected):
    monkeypatch.setenv("MONIKA_TELEMETRY_TOKEN", TOKEN)
    async def check():
        service = PerceptionService(source_mode="client")
        app = FastAPI()
        app.include_router(telemetry_router(lambda: service))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("192.168.0.9", 1234)), base_url="http://test"
        ) as client:
            headers = {"Authorization": credential} if credential else {}
            r = await client.post("/api/perception/client-heartbeat", json={"window": {"title": "editor"}}, headers=headers)
        assert r.status_code == expected
        assert bool(service.latest()) == (expected == 200)
    asyncio.run(check())


def test_client_mode_never_runs_server_sampler():
    async def check():
        sampler = AsyncMock(side_effect=AssertionError("wrong host"))
        service = PerceptionService(source_mode="client", sampler=sampler)
        await service.start()
        await asyncio.sleep(0)
        await service.stop()
        sampler.assert_not_called()
        assert service.prompt_block() == ""
    asyncio.run(check())


def test_mas_heartbeat_does_not_steal_pending_vision_directive(monkeypatch):
    from backend.perception.vision import VisionAnalyzer

    monkeypatch.setenv("MONIKA_TELEMETRY_TOKEN", TOKEN)

    async def check():
        service = PerceptionService(source_mode="client")
        va = VisionAnalyzer(allow_screenshots=True, provider="cliproxy", base_url="http://localhost:8317/v1")
        req = va.request_glance(reason="Inspect code")

        app = FastAPI()
        app.include_router(telemetry_router(lambda: service, vision_provider=lambda: va))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("192.168.0.9", 1234)), base_url="http://test"
        ) as client:
            r_mas = await client.post(
                "/api/perception/client-heartbeat",
                headers={"Authorization": "Bearer " + TOKEN, "User-Agent": "MAS-MonikaAI/1.0"},
                json={"window": {"title": "Monika After Story", "process": "DDLC.exe"}},
            )
            assert r_mas.status_code == 200
            assert "vision_directive" not in r_mas.json()
            assert va.status()["pending_request"] is True

            r_obs = await client.post(
                "/api/perception/client-heartbeat",
                headers={"Authorization": "Bearer " + TOKEN, "X-Monika-Client": "pc_observer"},
                json={"window": {"title": "Code", "process": "Code.exe"}},
            )
            assert r_obs.status_code == 200
            vd = r_obs.json().get("vision_directive") or {}
            assert vd.get("requested") is True
            assert vd.get("request_id") == req["request_id"]
            assert va.status()["pending_request"] is False

    asyncio.run(check())
