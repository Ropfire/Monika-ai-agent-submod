import os
import pytest
from pathlib import Path
from backend.memory.sqlite_store import SQLiteMemoryStore
from backend.memory.consolidator import MemoryConsolidator
from backend.memory.models import Fact, Episode, CoreMemoryBlock


@pytest.fixture
async def temp_memory_store(tmp_path: Path):
    db_file = tmp_path / "test_memory.db"
    diary_dir = tmp_path / "test_diary"
    store = SQLiteMemoryStore(db_path=str(db_file), diary_dir=str(diary_dir))
    await store.initialize()
    yield store
    await store.close()


@pytest.mark.asyncio
async def test_sqlite_facts_and_scoring(temp_memory_store: SQLiteMemoryStore):
    store = temp_memory_store

    # Добавляем два факта: один про чай, другой про космос
    f1 = Fact(content="Игрок очень любит пить зеленый чай с мятой", category="preferences", importance=0.8, tags=["чай", "напитки"])
    f2 = Fact(content="Игрока интересуют черные дыры и космология", category="interests", importance=0.6, tags=["космос", "наука"])
    
    await store.remember_fact(f1)
    await store.remember_fact(f2)

    # Поиск по запросу "зеленый чай": релевантный факт находится первым,
    # нерелевантный не обязан попадать в выборку (FTS сужает кандидатов).
    recalled = await store.recall_facts(query="зеленый чай", limit=2)
    assert recalled, "релевантный факт должен быть найден"
    assert recalled[0].fact.content == f1.content
    assert recalled[0].relevance_score > 0

    # Отдельный запрос находит второй факт.
    space = await store.recall_facts(query="космос", limit=2)
    assert any(item.fact.content == f2.content for item in space)


@pytest.mark.asyncio
async def test_episodes_recording_and_retrieval(temp_memory_store: SQLiteMemoryStore):
    store = temp_memory_store

    ep1 = Episode(
        summary="Беседа об оригами",
        user_input_raw="Ты когда-нибудь складывала бумажных журавликов?",
        agent_response_raw="Да, конечно! Это такое медитативное занятие...",
        emotion="smile",
        mas_expression="1eua"
    )
    await store.record_episode(ep1)

    episodes = await store.get_recent_episodes(limit=5)
    assert len(episodes) == 1
    assert episodes[0].summary == "Беседа об оригами"
    assert episodes[0].mas_expression == "1eua"


@pytest.mark.asyncio
async def test_core_memory_update(temp_memory_store: SQLiteMemoryStore):
    store = temp_memory_store

    initial_core = await store.get_core_memory()
    assert initial_core.player_name == "Player"

    initial_core.player_name = "Александр"
    initial_core.affection_level = 75.0
    initial_core.affection_status = "AFFCTIONATE"
    initial_core.active_player_preferences["food"] = "Пицца"

    success = await store.update_core_memory(initial_core)
    assert success is True

    updated_core = await store.get_core_memory()
    assert updated_core.player_name == "Александр"
    assert updated_core.affection_level == 75.0
    assert updated_core.active_player_preferences["food"] == "Пицца"


@pytest.mark.asyncio
async def test_diary_export_markdown(temp_memory_store: SQLiteMemoryStore):
    store = temp_memory_store

    # Записываем эпизод
    await store.record_episode(
        Episode(
            summary="Прогулка под дождём в мыслях",
            user_input_raw="У нас сегодня сильный дождь за окном",
            agent_response_raw="Дождь... Мне всегда нравился его тихий шелест.",
            mas_expression="1lsa"
        )
    )

    diary_path_str = await store.export_diary_markdown()
    diary_path = Path(diary_path_str)
    assert diary_path.exists()

    content = diary_path.read_text(encoding="utf-8")
    assert "# 📖 Дневник Моники" in content
    assert "У нас сегодня сильный дождь за окном" in content
    assert "1lsa" in content


@pytest.mark.asyncio
async def test_consolidator_heuristic_extraction(temp_memory_store: SQLiteMemoryStore):
    store = temp_memory_store
    consolidator = MemoryConsolidator(store)

    user_text = "Я люблю играть в шахматы и обожаю слушать классическую музыку"
    facts = consolidator.extract_facts_heuristic(user_text)

    assert len(facts) >= 2
    contents = [f.content for f in facts]
    assert any("шахматы" in c for c in contents)
    assert any("классическую музыку" in c for c in contents)

    # Проверяем сквозной process_turn
    saved_ids = await consolidator.process_turn(
        user_message=user_text,
        monika_reply="Шахматы развивают стратегическое мышление!",
        player_name="Михаил",
        affection=35.0
    )
    assert len(saved_ids) >= 2

    core = await store.get_core_memory()
    assert core.player_name == "Михаил"
    assert core.affection_level == 35.0
