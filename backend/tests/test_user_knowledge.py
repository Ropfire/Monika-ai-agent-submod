# -*- coding: utf-8 -*-
"""Knowledge benchmark reads the real memory, so it must not mutate it."""
import os
import shutil
import tempfile
from pathlib import Path

import pytest

from backend.benchmark.knowledge_tester import run_knowledge_benchmark
from backend.memory.sqlite_store import SQLiteMemoryStore

REAL_DB = Path(__file__).resolve().parent.parent / "data" / "memory.db"


@pytest.mark.asyncio
async def test_90_user_knowledge_questions():
    """
    Проверяет ответы на 90 контрольных вопросов, работая с копией базы,
    чтобы инициализация схемы не меняла реальную память пользователя.
    """
    if not REAL_DB.is_file():
        pytest.skip("Рабочая база памяти отсутствует")

    with tempfile.TemporaryDirectory() as tmp_dir:
        copy_path = Path(tmp_dir) / "memory_copy.db"
        shutil.copy2(str(REAL_DB), str(copy_path))
        store = SQLiteMemoryStore(db_path=str(copy_path), diary_dir=str(Path(tmp_dir) / "diary"))
        await store.initialize()
        try:
            report = await run_knowledge_benchmark(store)
        finally:
            await store.close()

    assert report["total_questions"] == 90
    assert report["passed"] >= 88, f"Failed questions: {[q for q in report['questions'] if not q['passed']]}"
    assert report["accuracy_percent"] >= 95.0

    breakdown = report["category_breakdown"]
    for cat in ["milestones", "personal", "skills_tech", "gaming_interests", "ddlc_lore", "future_philosophy"]:
        assert cat in breakdown, f"Category {cat} missing in breakdown"
        pass_rate = breakdown[cat]["passed"] / breakdown[cat]["total"]
        assert pass_rate >= 0.85, f"Category {cat} pass rate too low: {pass_rate}"
