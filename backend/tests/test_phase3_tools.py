"""Phase 3 tools: security, read-only files, notes, search, embodiment whitelist."""
import json
import os
from pathlib import Path

import pytest

from backend.embodiment.actions import normalize_actions
from backend.security.guard import SecurityGuard
from backend.tools.file_reader import FileAccessError, list_directory, read_text_file
from backend.tools.notes_manager import NotesError, NotesManager
from backend.tools.system_observer import get_system_info


def test_guard_blocks_execution_and_audits(tmp_path):
    audit = tmp_path / "audit.log"
    guard = SecurityGuard("SAFE", str(audit))
    assert guard.check("read_file", {"path": "x"}) is True
    assert guard.check("run_python", {"code": "print(1)"}) is False
    records = [json.loads(line) for line in audit.read_text(encoding="utf-8").splitlines()]
    assert [record["allowed"] for record in records] == [True, False]
    assert records[1]["action"] == "run_python"


def test_guard_masks_secret_parameters(tmp_path):
    audit = tmp_path / "audit.log"
    SecurityGuard("SAFE", str(audit)).check("search_web", {"api_key": "abc", "query": "ok"})
    record = json.loads(audit.read_text(encoding="utf-8").strip())
    assert record["params"]["api_key"] == "***"
    assert record["params"]["query"] == "ok"


def test_read_and_list_files(tmp_path):
    sample = tmp_path / "notes.txt"
    sample.write_text("строка1\nстрока2\nстрока3", encoding="utf-8")
    result = read_text_file(str(sample), offset=1, limit=1)
    assert result["content"] == "строка2"
    assert result["lines_total"] == 3

    listing = list_directory(str(tmp_path))
    assert any(entry["name"] == "notes.txt" for entry in listing["entries"])


def test_binary_and_missing_files_are_rejected(tmp_path):
    binary = tmp_path / "image.png"
    binary.write_bytes(b"\x89PNG\x00\x00binary")
    with pytest.raises(FileAccessError):
        read_text_file(str(binary))
    with pytest.raises(FileAccessError):
        read_text_file(str(tmp_path / "missing.txt"))


def test_notes_are_confined_to_their_directory(tmp_path):
    manager = NotesManager(tmp_path / "notes")
    manager.write_note("Мысли о книге", "Сегодня мы читали стихи.")
    assert manager.list_notes()[0]["title"].startswith("мысли-о-книге")
    assert "стихи" in manager.read_note("Мысли о книге")["content"]
    with pytest.raises(NotesError):
        manager.write_note("пустая", "   ")
    written = list((tmp_path / "notes").glob("*.md"))
    assert all(path.parent == tmp_path / "notes" for path in written)


def test_action_whitelist_drops_unknown_values():
    actions = normalize_actions(["kiss", "weather:rain", "weather:acid", "islands",
                                 "minigame:chess", "run_shell", "hug", "hug"])
    assert actions == [
        {"type": "affection", "value": "kiss"},
        {"type": "weather", "value": "rain"},
        {"type": "islands"},
        {"type": "minigame", "value": "chess"},
        {"type": "affection", "value": "hug"},
    ]


def test_system_info_is_bounded_and_typed():
    info = get_system_info()
    assert "local_time" in info and isinstance(info["local_time"], str)
    assert info.get("disk_total_gb", 0) > 0


def test_music_and_looks_follow_whitelist():
    actions = normalize_actions([
        "music:piano", "music:bogus", "music:silence", "music:calm",
        "weather:sun", "clothes", "hair", "clothes:any_argument_is_ignored",
    ])
    assert actions == [
        {"type": "music", "value": "piano"},
        {"type": "music", "value": "silence"},
        {"type": "weather", "value": "clear"},
        {"type": "clothes"},
        {"type": "hair"},
    ]


def test_expression_parser_extracts_parametrized_actions_and_topic():
    from backend.agent.expression_parser import ExpressionParser

    parser = ExpressionParser()
    text = "[topic:Парадокс времени] [e:1ekbfa] Посмотри в окно! [action:weather:rain] [action:music:piano] [action:kiss]"
    assert parser.extract_topic(text) == "Парадокс времени"

    segments, actions, triggers = parser.parse_segments(text)
    assert "weather:rain" in actions
    assert "music:piano" in actions
    assert "kiss" in actions
    assert "[topic:" not in segments[0]["text"]
    assert "[action:" not in segments[0]["text"]


def test_confirmation_is_required_for_heavy_actions():
    from backend.embodiment.actions import REQUIRE_CONFIRMATION

    assert {"islands", "minigame", "clothes", "hair"} <= REQUIRE_CONFIRMATION
    # Music and weather are ambient and applied without a prompt.
    assert "music" not in REQUIRE_CONFIRMATION
    assert "weather" not in REQUIRE_CONFIRMATION


def test_search_rejects_empty_query_and_filters_engine_errors():
    from backend.tools.web_search import SearchError, search_web

    with pytest.raises(SearchError):
        search_web("   ")


def test_search_python_honours_configured_interpreter(monkeypatch, tmp_path):
    from backend.tools import web_search

    fake = tmp_path / "python.exe"
    fake.write_text("", encoding="utf-8")
    monkeypatch.setenv("MONIKA_SEARCH_PYTHON", str(fake))
    assert web_search._search_python() == str(fake)


def test_search_adapter_reports_backend_failure(monkeypatch, tmp_path):
    """All engines failing must raise a clear error, not return junk rows."""
    from backend.tools import web_search

    script = tmp_path / "search.py"
    script.write_text(
        "import json,sys\nprint(json.dumps([{'engine':'error','title':'x','href':'','body':'fail'}]))\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(web_search, "_script_path", lambda: script)
    with pytest.raises(web_search.SearchError):
        web_search.search_web("запрос")

