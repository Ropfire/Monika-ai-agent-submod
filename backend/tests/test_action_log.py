"""Tests for unified ActionLogger, secret redaction, rotation, middleware, and /api/actions."""
import asyncio
import json

from fastapi.testclient import TestClient

import backend.main as main
from backend.security.action_log import (
    ActionLogger,
    get_action_logger,
    log_action,
    reset_request_id,
    sanitize_details,
    set_request_id,
)
from backend.security.guard import SecurityGuard


def test_sanitize_details_masks_nested_secrets_and_truncates():
    cleaned = sanitize_details({
        "api_key": "sk-super-secret",
        "nested": {"Authorization": "Bearer abc", "password_hash": "xyz", "ok": "hello"},
        "audio_base64": "QUFBQUFB",
        "long_text": "x" * 400,
    })
    assert cleaned["api_key"] == "***"
    assert cleaned["nested"]["Authorization"] == "***"
    assert cleaned["nested"]["password_hash"] == "***"
    assert cleaned["nested"]["ok"] == "hello"
    assert cleaned["audio_base64"] == "***"
    assert len(cleaned["long_text"]) == 241 and cleaned["long_text"].endswith("…")


def test_action_logger_writes_filters_and_rotates(tmp_path):
    log_path = tmp_path / "actions.log"
    al = ActionLogger(log_path, max_bytes=64 * 1024, backup_count=2)

    tok = set_request_id("req-abc123")
    try:
        al.log("agent", "agent.chat.start", actor="player", details={"token": "secret123", "len": 5})
        al.log("llm", "llm.generate", actor="monika", duration_ms=42.5, details={"model": "deepseek-v4.1"})
        al.log("auth", "auth.denied", status="denied", actor="unknown", details={"path": "/dashboard"})
    finally:
        reset_request_id(tok)

    all_entries = al.read_recent(limit=10)
    assert len(all_entries) == 3
    assert all_entries[0]["action"] == "auth.denied"
    assert all_entries[0]["request_id"] == "req-abc123"
    assert all_entries[2]["details"]["token"] == "***"

    only_llm = al.read_recent(category="llm")
    assert len(only_llm) == 1 and only_llm[0]["duration_ms"] == 42.5

    only_denied = al.read_recent(status="denied")
    assert len(only_denied) == 1 and only_denied[0]["category"] == "auth"

    stats = al.stats()
    assert stats["sampled_count"] == 3
    assert stats["by_category"]["llm"] == 1
    assert stats["by_status"]["denied"] == 1


def test_security_guard_emits_to_action_log(tmp_path):
    audit = tmp_path / "audit.log"
    guard = SecurityGuard("SAFE", str(audit))
    assert guard.check("read_file", {"path": "README.md", "token": "hide"}) is True
    assert guard.check("run_shell", {"cmd": "whoami"}) is False

    entries = get_action_logger().read_recent(category="tool")
    actions = {e["action"]: e["status"] for e in entries}
    assert actions["tool.read_file"] == "ok"
    assert actions["tool.run_shell"] == "denied"
    for e in entries:
        assert "hide" not in json.dumps(e)


def test_http_middleware_and_actions_api(monkeypatch):
    monkeypatch.setenv("MONIKA_API_TOKEN", "test-secret-api-token-32-characters-long")
    with TestClient(main.app) as client:
        # Unauthorized request logs auth.denied and returns X-Request-ID
        r_unauth = client.get("/api/actions")
        assert r_unauth.status_code == 401
        assert r_unauth.headers.get("x-request-id")

        headers = {
            "Authorization": "Bearer test-secret-api-token-32-characters-long",
            "X-Request-ID": "custom-req-99",
        }
        # Ingest client action
        r_post = client.post(
            "/api/actions/client",
            headers=headers,
            json={"action": "client.chat.send", "details": {"msg_len": 12}},
        )
        assert r_post.status_code == 200
        assert r_post.headers.get("x-request-id") == "custom-req-99"

        # Oversized client payload rejected
        r_big = client.post(
            "/api/actions/client",
            headers=headers,
            json={"action": "client.big", "details": {"blob": "a" * 5000}},
        )
        assert r_big.status_code == 413

        # Query actions & stats
        r_list = client.get("/api/actions?limit=50", headers=headers)
        assert r_list.status_code == 200
        entries = r_list.json()["entries"]
        cats = {e["category"] for e in entries}
        assert "auth" in cats
        assert "client" in cats
        assert "http" in cats

        r_stats = client.get("/api/actions/stats", headers=headers)
        assert r_stats.status_code == 200
        assert r_stats.json()["sampled_count"] >= 3

        # Dashboard HTML contains the new action log viewer
        r_dash = client.get("/dashboard", headers=headers)
        assert r_dash.status_code == 200
        assert "actions-table-body" in r_dash.text
        assert "loadActionLog" in r_dash.text
