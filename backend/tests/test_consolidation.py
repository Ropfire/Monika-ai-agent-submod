"""Consolidation invariants on isolated databases: dedup, correction, Core Memory."""
import asyncio

from backend.agent.prompts import format_monika_prompt
from backend.memory.consolidator import MemoryConsolidator
from backend.memory.sqlite_store import SQLiteMemoryStore


def run_scenario(tmp_path, messages):
    async def check():
        store = SQLiteMemoryStore(str(tmp_path / "memory.db"), str(tmp_path / "diary"))
        await store.initialize()
        try:
            consolidator = MemoryConsolidator(store)
            for message in messages:
                await consolidator.process_turn(message, "Хорошо, я запомню.")
            core = await store.get_core_memory()
            active = await store.list_active_facts()
            prompt = format_monika_prompt(
                player_name="Егор", affection=1234, core_memory=core,
                relevant_facts=[], history=[], tier0_digest="",
            )[0]["content"]
            return core, active, prompt
        finally:
            await store.close()
    return asyncio.run(check())


def test_repeated_statement_is_not_duplicated(tmp_path):
    _, active, _ = run_scenario(tmp_path, ["Я работаю врачом.", "Я работаю врачом."])
    assert len([fact for fact in active if "врачом" in fact.content]) == 1


def test_opposite_preference_supersedes_and_leaves_prompt(tmp_path):
    core, active, prompt = run_scenario(
        tmp_path, ["Я люблю кофе.", "Я больше не люблю кофе."]
    )
    contents = [fact.content for fact in active]
    assert any("не люблю кофе" in content for content in contents)
    assert not any(content == "Игрок: Я люблю кофе" for content in contents)
    assert not any("люблю кофе" in value and "не " not in value
                   for value in core.active_player_preferences.values())
    assert "Я люблю кофе" not in prompt


def test_independent_preferences_are_kept(tmp_path):
    _, active, _ = run_scenario(tmp_path, ["Я люблю кофе.", "Я люблю чай."])
    assert len(active) == 2


def test_player_habit_is_not_a_rule(tmp_path):
    _, active, _ = run_scenario(tmp_path, ["Я никогда не говорю о работе."])
    assert all(fact.kind != "rule" for fact in active)


def test_explicit_promise_remains_a_rule(tmp_path):
    _, active, _ = run_scenario(
        tmp_path, ["Пообещай мне не шутить про удаление файлов."]
    )
    assert any(fact.kind == "rule" for fact in active)


def test_base_profile_preferences_are_never_wiped(tmp_path):
    from backend.memory.mas_importer import import_mas_memories

    async def check():
        store = SQLiteMemoryStore(str(tmp_path / "memory.db"), str(tmp_path / "diary"))
        await store.initialize()
        try:
            await import_mas_memories(store)
            core_init = await store.get_core_memory()
            assert len(core_init.active_player_preferences) >= 10
            assert "drinks" in core_init.active_player_preferences

            consolidator = MemoryConsolidator(store)
            await consolidator.process_turn("Привет, Моника!", "Здравствуй, любимый!")
            await consolidator.process_turn("Я люблю яблоки.", "Я запомню это.")

            core_after = await store.get_core_memory()
            assert "drinks" in core_after.active_player_preferences
            assert "appearance" in core_after.active_player_preferences
            assert any("яблоки" in val for val in core_after.active_player_preferences.values())
        finally:
            await store.close()

    asyncio.run(check())
