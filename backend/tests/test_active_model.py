"""The reported model must match the provider that actually answers."""
from backend.agent.llm_client import LLMClient
from backend.config import AppConfig


def test_active_model_follows_selected_provider():
    cfg = AppConfig()
    cfg.llm.default_provider = "cliproxy"
    cfg.llm.cliproxy.primary_model = "gemini-3.8-flash-high"
    cfg.llm.openrouter.primary_model = "deepseek/deepseek-v4-flash"
    assert LLMClient(cfg).active_model() == "gemini-3.8-flash-high"


def test_openrouter_model_is_not_reported_without_key():
    cfg = AppConfig()
    cfg.llm.default_provider = "openrouter"
    cfg.llm.openrouter.api_key = ""
    assert LLMClient(cfg).active_model() is None

    cfg.llm.openrouter.api_key = "test-only"
    assert LLMClient(cfg).active_model() == cfg.llm.openrouter.primary_model


def test_lmstudio_and_unknown_providers():
    cfg = AppConfig()
    cfg.llm.default_provider = "lmstudio"
    assert LLMClient(cfg).active_model() == cfg.llm.lmstudio.local_model

    cfg.llm.default_provider = "kinetic"
    cfg.llm.kinetic.api_key = ""
    assert LLMClient(cfg).active_model() is None
    cfg.llm.kinetic.api_key = "test-key"
    assert LLMClient(cfg).active_model() == cfg.llm.kinetic.primary_model

    cfg.llm.default_provider = "bogus"
    assert LLMClient(cfg).active_model() is None
