"""Provider selection must never leak conversation data to another service."""
import asyncio
from unittest.mock import AsyncMock

from backend.agent.llm_client import LLMClient
from backend.config import AppConfig


def test_cliproxy_failure_stays_on_selected_gateway():
    cfg = AppConfig()
    cfg.llm.openrouter.api_key = "test-only"
    client = LLMClient(cfg)
    client._call_cliproxy = AsyncMock(side_effect=RuntimeError("offline"))
    client._call_openrouter = AsyncMock()
    client._call_lmstudio = AsyncMock()
    response = asyncio.run(client.generate([{"role": "user", "content": "private"}]))
    assert "помехи" in response
    assert client._call_cliproxy.await_count == 2
    client._call_openrouter.assert_not_called()
    client._call_lmstudio.assert_not_called()


def test_cliproxy_empty_primary_tries_fallback():
    client = LLMClient(AppConfig())
    client._call_cliproxy = AsyncMock(side_effect=[None, "ответ"])
    assert asyncio.run(client.generate([])) == "ответ"
    assert client._call_cliproxy.await_count == 2


def test_cliproxy_duplicate_models_are_not_retried():
    cfg = AppConfig()
    cfg.llm.cliproxy.fallback_model = cfg.llm.cliproxy.primary_model
    client = LLMClient(cfg)
    client._call_cliproxy = AsyncMock(return_value=None)
    asyncio.run(client.generate([]))
    assert client._call_cliproxy.await_count == 1


def test_lmstudio_selection_does_not_call_cloud():
    cfg = AppConfig()
    cfg.llm.default_provider = "lmstudio"
    cfg.llm.openrouter.api_key = "test-only"
    client = LLMClient(cfg)
    client._call_cliproxy = AsyncMock()
    client._call_openrouter = AsyncMock()
    client._call_lmstudio = AsyncMock(return_value="локальный ответ")
    assert asyncio.run(client.generate([])) == "локальный ответ"
    client._call_cliproxy.assert_not_called()
    client._call_openrouter.assert_not_called()


def test_kinetic_selection_stays_on_kinetic_gateway():
    cfg = AppConfig()
    cfg.llm.default_provider = "kinetic"
    cfg.llm.kinetic.api_key = "test-kinetic-key"
    cfg.llm.openrouter.api_key = "test-openrouter-key"
    client = LLMClient(cfg)
    client._call_kinetic = AsyncMock(side_effect=[None, "ответ kinetic"])
    client._call_cliproxy = AsyncMock()
    client._call_openrouter = AsyncMock()
    assert asyncio.run(client.generate([{"role": "user", "content": "hi"}])) == "ответ kinetic"
    assert client._call_kinetic.await_count == 2
    client._call_cliproxy.assert_not_called()
    client._call_openrouter.assert_not_called()
