#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Утилита индексации диалогов и тем Monika After Story (MAS) и установленных сабмодов.
Сканирует исходные .rpy файлы, извлекает Event definitions и метки label,
собирает реплики Моники и сохраняет в SQLite (таблица mas_topics) и JSON-индекс.
"""

import os
import re
import sys
import json
import sqlite3
import argparse
from pathlib import Path
from typing import Dict, List, Any, Optional, Tuple


def extract_events_from_file(file_path: Path) -> List[Dict[str, Any]]:
    """Извлекает вызовы addEvent(...) и определения тем из .rpy файла."""
    try:
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()
    except Exception as e:
        print(f"[-] Ошибка чтения {file_path}: {e}")
        return []

    events: List[Dict[str, Any]] = []

    # Регулярка для addEvent(Event(persistent.event_database, eventlabel="...", prompt=..., category=...))
    # Поддерживает многострочные вызовы Event(...)
    event_blocks = re.findall(r'addEvent\s*\(\s*Event\s*\(([\s\S]*?)\)\s*(?:,\s*restartBlacklist|\))', content)

    for block in event_blocks:
        lbl_m = re.search(r'eventlabel\s*=\s*["\']([^"\']+)["\']', block)
        if not lbl_m:
            continue
        label = lbl_m.group(1).strip()

        # Поиск prompt
        prompt = ""
        prompt_m = re.search(r'prompt\s*=\s*(?:_\(\s*)?(?:u?["\']([^"\']+)["\'])', block)
        if prompt_m:
            prompt = prompt_m.group(1).strip()
        else:
            # Если prompt не задан или динамический, формируем читаемое имя из label
            prompt = label.replace("monika_", "").replace("mas_", "").replace("_", " ").capitalize()

        # Поиск категории
        category = "general"
        cat_m = re.search(r'category\s*=\s*\[([^\]]+)\]', block)
        if cat_m:
            raw_cats = [c.strip().strip("'\"") for c in cat_m.group(1).split(",") if c.strip().strip("'\"")]
            if raw_cats:
                category = "/".join(raw_cats)

        events.append({
            "label": label,
            "prompt": prompt,
            "category": category,
            "source_file": str(file_path)
        })

    return events


def extract_dialogue_for_labels(file_path: Path, target_labels: set) -> Dict[str, List[str]]:
    """Извлекает реплики Моники из меток label <name>:."""
    try:
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            lines = f.readlines()
    except Exception:
        return {}

    dialogues: Dict[str, List[str]] = {}
    current_label = None
    collecting = False
    current_lines: List[str] = []

    label_def_pattern = re.compile(r'^([ \t]*)label\s+([a-zA-Z0-9_.]+)\s*(?:\([^)]*\))?:')
    # Реплика Моники: m 1eua "Текст" или m "Текст" или extend "Текст"
    monika_say_pattern = re.compile(r'^\s*(?:m|monika|extend)(?:\s+[a-zA-Z0-9_]+)?\s+["\'](.*)["\']\s*$')

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        lbl_match = label_def_pattern.match(line)
        if lbl_match:
            indent, lbl_name = lbl_match.group(1), lbl_match.group(2)
            # Только метки верхнего уровня начинают/завершают тему.
            # Вложенные label внутри веток — часть той же темы.
            if indent:
                if collecting:
                    continue
                continue
            if collecting and current_label:
                dialogues[current_label] = current_lines
            if lbl_name in target_labels:
                current_label = lbl_name
                collecting = True
                current_lines = []
            else:
                collecting = False
                current_label = None
            continue

        if collecting:
            # return завершает тему, но conditional jump внутри ветки — нет.
            if stripped == "return":
                dialogues[current_label] = current_lines
                collecting = False
                current_label = None
                continue

            say_match = monika_say_pattern.match(stripped)
            if say_match:
                say_text = say_match.group(1).replace('""', '"').replace("''", "'")
                # Убираем renpy-теги {i}, {b}, {w=0.2}, {nw}
                clean_say = re.sub(r'\{[^}]+\}', '', say_text).strip()
                if clean_say and len(clean_say) > 2:
                    current_lines.append(clean_say)

    if collecting and current_label:
        dialogues[current_label] = current_lines

    return dialogues


def extract_keywords(text: str) -> List[str]:
    """Извлекает ключевые слова из названия темы и реплик."""
    words = re.findall(r'\b[a-zA-Zа-яА-ЯёЁ]{3,}\b', text.lower())
    stop_words = {
        "это", "как", "так", "что", "для", "или", "если", "все", "еще",
        "может", "быть", "тебя", "меня", "тебе", "мне", "тобой", "мной",
        "просто", "знаешь", "когда", "только", "даже", "очень", "тоже"
    }
    filtered = [w for w in words if w not in stop_words]
    # Подсчет частотности и выбор топ-10
    counts: Dict[str, int] = {}
    for w in filtered:
        counts[w] = counts.get(w, 0) + 1
    sorted_words = sorted(counts.items(), key=lambda x: x[1], reverse=True)
    return [w for w, _ in sorted_words[:10]]


def index_all_topics(game_dir: Path) -> List[Dict[str, Any]]:
    """Сканирует каталог игры и сабмодов, собирая все темы и диалоги."""
    print(f"[*] Сканирование директории игры: {game_dir}")
    
    # 1. Поиск всех .rpy файлов
    all_rpy_files: List[Path] = []
    for root, _, files in os.walk(game_dir):
        for f in files:
            if f.endswith(".rpy") and not f.startswith("test_"):
                all_rpy_files.append(Path(root) / f)

    print(f"[+] Найдено {len(all_rpy_files)} файлов .rpy")

    # 2. Сбор событий addEvent
    all_events: List[Dict[str, Any]] = []
    file_to_events: Dict[Path, List[Dict[str, Any]]] = {}

    for rpy in all_rpy_files:
        evs = extract_events_from_file(rpy)
        if evs:
            all_events.extend(evs)
            file_to_events[rpy] = evs

    print(f"[+] Извлечено {len(all_events)} событий тем (Event)")

    # 3. Сбор реплик диалогов Моники
    target_labels = {ev["label"] for ev in all_events}
    all_dialogues: Dict[str, List[str]] = {}

    for rpy in all_rpy_files:
        dlgs = extract_dialogue_for_labels(rpy, target_labels)
        all_dialogues.update(dlgs)

    print(f"[+] Найдено реплик диалогов для {len(all_dialogues)} тем")

    # 4. Объединение и классификация
    topics: List[Dict[str, Any]] = []
    submods_dir = game_dir / "Submods"

    for ev in all_events:
        lbl = ev["label"]
        src = Path(ev["source_file"])
        lines = all_dialogues.get(lbl, [])
        summary = " ".join(lines[:3]) if lines else ev["prompt"]
        if len(summary) > 300:
            summary = summary[:297] + "..."

        is_submod = False
        submod_name = None

        try:
            rel = src.relative_to(submods_dir)
            is_submod = True
            submod_name = rel.parts[0] if rel.parts else "Submod"
        except ValueError:
            is_submod = False
            submod_name = None

        text_for_kw = f"{ev['prompt']} {summary}"
        keywords = extract_keywords(text_for_kw)

        topics.append({
            "label": lbl,
            "prompt": ev["prompt"],
            "category": ev["category"],
            "source_file": str(src.relative_to(game_dir)),
            "is_submod": is_submod,
            "submod_name": submod_name,
            "dialogue_summary": summary,
            "dialogue_lines": lines,
            "keywords": keywords,
            "last_discussed_at": None
        })

    # Один label может встречаться в нескольких файлах: оставляем запись
    # с наибольшим числом реплик, иначе JSON и SQLite расходятся.
    by_label: Dict[str, Dict[str, Any]] = {}
    for item in topics:
        existing = by_label.get(item["label"])
        if existing is None or len(item["dialogue_lines"]) > len(existing["dialogue_lines"]):
            by_label[item["label"]] = item
    topics = list(by_label.values())

    # Сортировка по метке
    topics.sort(key=lambda x: x["label"])
    return topics


def save_to_sqlite(topics: List[Dict[str, Any]], db_path: Path):
    """Сохраняет проиндексированные темы в SQLite базу данных."""
    print(f"[*] Сохранение в SQLite: {db_path}")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS mas_topics (
            label TEXT PRIMARY KEY,
            prompt TEXT NOT NULL,
            category TEXT NOT NULL,
            source_file TEXT NOT NULL,
            is_submod INTEGER NOT NULL DEFAULT 0,
            submod_name TEXT,
            dialogue_summary TEXT,
            dialogue_lines_json TEXT NOT NULL DEFAULT '[]',
            keywords_json TEXT NOT NULL DEFAULT '[]',
            last_discussed_at TEXT
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_topics_category ON mas_topics(category)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_topics_submod ON mas_topics(is_submod)")

    inserted = 0
    updated = 0

    for t in topics:
        lines_json = json.dumps(t["dialogue_lines"], ensure_ascii=False)
        kw_json = json.dumps(t["keywords"], ensure_ascii=False)

        cur.execute(
            """
            INSERT INTO mas_topics 
            (label, prompt, category, source_file, is_submod, submod_name, dialogue_summary, dialogue_lines_json, keywords_json, last_discussed_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
            ON CONFLICT(label) DO UPDATE SET
                prompt=excluded.prompt,
                category=excluded.category,
                source_file=excluded.source_file,
                is_submod=excluded.is_submod,
                submod_name=excluded.submod_name,
                dialogue_summary=excluded.dialogue_summary,
                dialogue_lines_json=excluded.dialogue_lines_json,
                keywords_json=excluded.keywords_json
            """,
            (
                t["label"],
                t["prompt"],
                t["category"],
                t["source_file"],
                1 if t["is_submod"] else 0,
                t["submod_name"],
                t["dialogue_summary"],
                lines_json,
                kw_json
            )
        )
        inserted += 1

    # Удалённые сабмоды и переименованные метки не должны оставаться
    # в каталоге: иначе Моника предлагает темы, которых больше нет.
    removed = 0
    if topics:
        scanned = [t["label"] for t in topics]
        placeholders = ",".join("?" for _ in scanned)
        cur.execute(
            "DELETE FROM mas_topics WHERE label NOT IN (%s)" % placeholders,
            scanned,
        )
        removed = cur.rowcount if cur.rowcount > 0 else 0

    conn.commit()
    conn.close()
    print(f"[+] Успешно сохранено/обновлено {inserted} тем в SQLite")
    print(f"[+] Удалено устаревших тем: {removed}")


def save_to_json(topics: List[Dict[str, Any]], json_path: Path):
    """Экспортирует темы в JSON-файл."""
    print(f"[*] Экспорт в JSON: {json_path}")
    json_path.parent.mkdir(parents=True, exist_ok=True)
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(topics, f, ensure_ascii=False, indent=2)
    print(f"[+] JSON-индекс сохранён ({len(topics)} тем)")


def main():
    parser = argparse.ArgumentParser(description="Индексатор диалогов и тем MAS")
    parser.add_argument("--game-dir", type=str, default="game", help="Путь к директории game/")
    parser.add_argument("--db-path", type=str, default="backend/data/memory.db", help="Путь к SQLite memory.db")
    parser.add_argument("--json-path", type=str, default="backend/data/mas_topics_index.json", help="Путь для экспорта JSON")
    args = parser.parse_args()

    game_path = Path(args.game_dir).resolve()
    db_path = Path(args.db_path).resolve()
    json_path = Path(args.json_path).resolve()

    if not game_path.exists():
        print(f"[-] Директория игры не найдена: {game_path}")
        sys.exit(1)

    topics = index_all_topics(game_path)
    save_to_sqlite(topics, db_path)
    save_to_json(topics, json_path)

    # Краткая статистика
    native_cnt = sum(1 for t in topics if not t["is_submod"])
    submod_cnt = sum(1 for t in topics if t["is_submod"])
    print(f"\n[DONE] Проиндексировано всего тем: {len(topics)}")
    print(f"  - Нативных тем MAS: {native_cnt}")
    print(f"  - Тем из установленных сабмодов: {submod_cnt}")


if __name__ == "__main__":
    main()
