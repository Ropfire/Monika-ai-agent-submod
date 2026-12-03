"""Indexer regressions: stale topics, nested labels, conditional jumps."""
import sqlite3
from pathlib import Path

from tools.index_mas_dialogues import (
    extract_dialogue_for_labels,
    extract_events_from_file,
    save_to_sqlite,
)


def write(tmp_path: Path, name: str, body: str) -> Path:
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return path


def test_dialogue_survives_conditional_jump_and_nested_label(tmp_path):
    script = write(tmp_path, "topics.rpy", '''
label monika_orchestra:
    m 1eua "Сначала о скрипке."
    if renpy.seen_label("x"):
        jump monika_orchestra_cancel
    m 1eua "А теперь о пианино."
    label .inner:
    m 1eua "И немного о губной гармошке."
    return
''')
    dialogues = extract_dialogue_for_labels(script, {"monika_orchestra"})
    lines = dialogues["monika_orchestra"]
    assert "Сначала о скрипке." in lines
    assert "А теперь о пианино." in lines
    assert "И немного о губной гармошке." in lines


def test_events_are_parsed_with_prompt(tmp_path):
    script = write(tmp_path, "events.rpy", '''
addEvent(
    Event(
        persistent.event_database,
        eventlabel="monika_coffee",
        prompt=_("Поговорить о кофе"),
        category=["interests"],
        pool=True,
    ),
    restartBlacklist=True,
)
''')
    events = extract_events_from_file(script)
    assert events and events[0]["label"] == "monika_coffee"
    assert events[0]["prompt"] == "Поговорить о кофе"


def topic(label, prompt):
    return {
        "label": label, "prompt": prompt, "category": "general",
        "source_file": "game/topics.rpy", "is_submod": False,
        "submod_name": None, "dialogue_summary": "", "dialogue_lines": [],
        "keywords": [],
    }


def test_reindex_removes_deleted_topics_and_keeps_history(tmp_path):
    db = tmp_path / "topics.db"
    save_to_sqlite([topic("a", "Тема A"), topic("b", "Тема B")], db)
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE mas_topics SET last_discussed_at='2026-01-01T00:00:00+00:00' WHERE label='a'")

    save_to_sqlite([topic("a", "Тема A")], db)
    with sqlite3.connect(db) as conn:
        labels = [row[0] for row in conn.execute("SELECT label FROM mas_topics")]
        discussed = conn.execute("SELECT last_discussed_at FROM mas_topics WHERE label='a'").fetchone()[0]
    assert labels == ["a"]
    assert discussed == "2026-01-01T00:00:00+00:00"


def test_empty_scan_does_not_destroy_catalog(tmp_path):
    db = tmp_path / "topics.db"
    save_to_sqlite([topic("a", "Тема A")], db)
    save_to_sqlite([], db)
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM mas_topics").fetchone()[0] == 1
