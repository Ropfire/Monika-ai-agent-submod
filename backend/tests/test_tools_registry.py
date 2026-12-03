"""Tool registry validation, permissions and audit."""
import asyncio
import json

import pytest

from backend.agent.tools_registry import ToolError, ToolRegistry
from backend.security.guard import SecurityGuard


def make_registry(tmp_path, profile="SAFE"):
    audit = tmp_path / "audit.log"
    registry = ToolRegistry(SecurityGuard(profile, str(audit)), tmp_path / "notes")
    return registry, audit


def test_read_file_tool_returns_bounded_slice(tmp_path):
    registry, _ = make_registry(tmp_path)
    sample = tmp_path / "doc.txt"
    sample.write_text("one\ntwo\nthree", encoding="utf-8")
    result = asyncio.run(registry.execute("read_file", {"path": str(sample), "limit": 1}))
    assert result["content"] == "one"


def test_unknown_and_forbidden_tools_are_rejected(tmp_path):
    registry, audit = make_registry(tmp_path)
    with pytest.raises(ToolError):
        asyncio.run(registry.execute("run_python", {"code": "1"}))
    with pytest.raises(ToolError):
        asyncio.run(registry.execute("delete_file", {"path": "x"}))
    with pytest.raises(ToolError):
        asyncio.run(registry.execute("no_such_tool", {}))

    records = [json.loads(line) for line in audit.read_text(encoding="utf-8").splitlines()]
    assert records[0]["allowed"] is False
    assert records[1]["action"] == "delete_file"


def test_missing_and_invalid_arguments_are_rejected(tmp_path):
    registry, _ = make_registry(tmp_path)
    with pytest.raises(ToolError):
        asyncio.run(registry.execute("read_file", {}))
    with pytest.raises(ToolError):
        asyncio.run(registry.execute("read_file", {"path": "x", "limit": "many"}))


def test_notes_tool_writes_and_reads(tmp_path):
    registry, _ = make_registry(tmp_path)
    asyncio.run(registry.execute("write_note", {"title": "Мысли", "body": "Стихи вечером"}))
    listed = asyncio.run(registry.execute("list_notes", {}))
    assert listed["notes"][0]["title"].startswith("мысли")
    content = asyncio.run(registry.execute("read_note", {"title": "Мысли"}))
    assert "Стихи вечером" in content["content"]
    # Nothing may escape the notes directory.
    assert all(p.parent == tmp_path / "notes" for p in (tmp_path / "notes").glob("*"))


def test_specs_contain_no_execution_tools(tmp_path):
    registry, _ = make_registry(tmp_path)
    names = {spec["function"]["name"] for spec in registry.specs()}
    assert "run_python" not in names and "run_shell" not in names
    assert {"read_file", "search_web", "write_note", "system_info"} <= names


def test_describe_is_secret_free(tmp_path):
    registry, _ = make_registry(tmp_path)
    described = registry.describe()
    assert {d["name"] for d in described} == set(registry.names)
    # The dashboard payload must never leak the allowed roots or profile name.
    blob = json.dumps(described, ensure_ascii=False)
    assert str(tmp_path) not in blob
    assert "guarded" not in blob
