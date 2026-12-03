"""Default guard must honour config.yaml and let the env var override it."""
import backend.main as main
from backend.config import config
from backend.security.guard import default_guard


def test_config_profile_is_used(monkeypatch):
    monkeypatch.delenv("MONIKA_SECURITY_PROFILE", raising=False)
    monkeypatch.setattr(config.security, "profile", "DEVELOPER")
    assert default_guard().profile == "DEVELOPER"


def test_environment_overrides_config(monkeypatch):
    monkeypatch.setattr(config.security, "profile", "DEVELOPER")
    monkeypatch.setenv("MONIKA_SECURITY_PROFILE", "SAFE")
    assert default_guard().profile == "SAFE"


def test_unknown_profile_is_rejected():
    import pytest
    from backend.security.guard import SecurityGuard

    with pytest.raises(ValueError):
        SecurityGuard("ROOT", "audit.log")


def test_app_registry_profile_matches_config():
    """The registry is built at startup from config; profiles must agree."""
    import os

    expected = os.getenv("MONIKA_SECURITY_PROFILE") or config.security.profile
    assert main.agent_loop.tool_registry.guard.profile == expected
