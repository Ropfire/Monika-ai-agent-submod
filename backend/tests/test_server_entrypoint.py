"""Server entrypoint and DB path overrides for safe smoke runs."""
import backend.main as main
from backend.config import AppConfig, load_config


def test_run_server_uses_configured_host_and_port(monkeypatch):
    import uvicorn

    captured = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: captured.update(kwargs, app=app))
    monkeypatch.setattr(main.config.server, "host", "127.0.0.1")
    monkeypatch.setattr(main.config.server, "port", 23999)

    main.run_server()

    assert captured["app"] == "backend.main:app"
    assert captured["host"] == "127.0.0.1"
    assert captured["port"] == 23999


def test_env_overrides_memory_paths(monkeypatch, tmp_path):
    monkeypatch.setenv("MONIKA_MEMORY_DB", str(tmp_path / "custom.db"))
    monkeypatch.setenv("MONIKA_DIARY_DIR", str(tmp_path / "diary"))
    monkeypatch.setenv("MONIKA_SECURITY_PROFILE", "DEVELOPER")

    cfg = load_config()

    assert cfg.memory.get_resolved_db_path() == tmp_path / "custom.db"
    assert cfg.memory.get_resolved_diary_dir() == tmp_path / "diary"
    assert cfg.security.profile == "DEVELOPER"


def test_defaults_are_used_without_env(monkeypatch):
    for name in ("MONIKA_MEMORY_DB", "MONIKA_DIARY_DIR", "MONIKA_SECURITY_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    cfg = load_config()
    assert str(cfg.memory.sqlite_db_path).endswith("memory.db")
    assert cfg.security.profile in {"SAFE", "DEVELOPER", "UNRESTRICTED"}
