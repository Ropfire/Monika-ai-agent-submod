"""API token guard, CORS configuration, and perception escalation tests."""
import asyncio

from fastapi.testclient import TestClient

import backend.main as main
from backend.perception.service import PerceptionService


def test_api_token_protects_private_routes_when_enabled(monkeypatch):
    monkeypatch.setenv("MONIKA_API_TOKEN", "super-secret-api-token-32-chars-minimum")
    with TestClient(main.app) as client:
        assert client.get("/health").status_code in (200, 503)
        assert client.get("/version").status_code == 200
        assert client.get("/dashboard").status_code == 401
        assert client.post("/savefile", json={"mas_playername": "Mallory"}).status_code == 401
        assert client.get("/api/tools").status_code == 401

        # Query token on /dashboard succeeds and sets HttpOnly cookie
        dash = client.get("/dashboard?token=super-secret-api-token-32-chars-minimum")
        assert dash.status_code == 200
        assert "monika_api_token" in dash.cookies

        # Subsequent request with cookie or Bearer succeeds
        assert client.get("/api/tools").status_code == 200
        assert client.get(
            "/api/tools",
            headers={"Authorization": "Bearer super-secret-api-token-32-chars-minimum"},
        ).status_code == 200


def test_perception_service_flags_unfamiliar_app_escalation():
    service = PerceptionService(store=None, source_mode="client", stale_seconds=120)

    async def run():
        await service.accept_snapshot({
            "window": {"title": "My Unknown Tool", "process": "obscure_app.exe", "pid": 42},
            "system": {"cpu_percent": 10.0, "memory_used_percent": 40.0},
        })
        assert service.needs_escalation() is True
        assert "Незнакомое приложение" in service.prompt_block()
        assert service.needs_escalation(known_apps=["obscure_app.exe"]) is False
        assert "Незнакомое приложение" not in service.prompt_block(known_apps=["obscure_app.exe"])

    asyncio.run(run())
