import pytest
import os
import tempfile
from pathlib import Path
from fastapi.testclient import TestClient

from backend.memory.models import CoreMemoryBlock
from backend.memory.sqlite_store import SQLiteMemoryStore
from backend.memory.mas_importer import import_mas_memories
from backend.main import app


@pytest.mark.asyncio
async def test_mas_importer_logic():
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = os.path.join(tmp_dir, "test_memory.db")
        diary_dir = os.path.join(tmp_dir, "diary")
        store = SQLiteMemoryStore(db_path=db_path, diary_dir=diary_dir)
        await store.initialize()

        sample_data = {
            "core": {
                "player_name": "Егор",
                "affection_level": 7916.85,
                "first_kiss": "2021-02-12 18:12:45",
                "promise_ring": True,
                "player_birthday": "2007-05-23"
            },
            "facts": [
                {
                    "content": "Первый поцелуй Егора и Моники произошел 12 февраля 2021 года.",
                    "category": "milestones",
                    "importance": 1.0,
                    "source": "MAS_SAVE"
                },
                {
                    "content": "Егор любит слушать рок и джаз.",
                    "category": "preferences",
                    "importance": 0.85,
                    "source": "MAS_SAVE"
                }
            ]
        }

        try:
            # Первый запуск импорта
            res = await import_mas_memories(store, data=sample_data)
            assert res["status"] == "ok"
            assert res["facts_imported"] >= 2

            # Проверка Core Memory
            core = await store.get_core_memory()
            assert core.player_name == "Егор"
            assert core.affection_level == 7916.85
            assert core.affection_status == "ENAMORED"
            assert len(core.key_relationship_facts) >= 2
            assert "appearance" in core.active_player_preferences

            # Второй запуск (проверка дедупликации)
            res2 = await import_mas_memories(store, data=sample_data)
            assert res2["facts_imported"] == 0
            assert res2["facts_skipped"] >= 2
        finally:
            await store.close()


def test_import_mas_api_endpoint(tmp_path, monkeypatch):
    """
    Эндпоинт проверяется на изолированном хранилище: без подмены глобального
    store вызов открыл бы и изменил рабочую базу памяти.
    """
    import backend.main as main_module

    # Соединение aiosqlite привязано к event loop: создаём и закрываем его
    # только внутри lifespan TestClient, иначе воркер-поток падает.
    store = SQLiteMemoryStore(
        db_path=str(tmp_path / "api.db"), diary_dir=str(tmp_path / "diary")
    )
    monkeypatch.setattr(main_module, "memory_store", store)
    monkeypatch.setattr(main_module.config.perception, "enabled", False)

    with TestClient(app) as client:
        response = client.post("/api/memory/import_mas", json={})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["player_name"] == "Егор"
    assert data["affection_level"] == 7916.85
