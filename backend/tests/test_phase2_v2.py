import os
import asyncio
import shutil
import pytest
from pathlib import Path

from backend.memory.sqlite_store import SQLiteMemoryStore
from backend.memory.models import Fact, TopicItem
from backend.agent.expression_parser import ExpressionParser

WORKSPACE_TEST_DIR = Path(__file__).resolve().parent.parent / "data" / "test_tmp"


def setup_module():
    WORKSPACE_TEST_DIR.mkdir(parents=True, exist_ok=True)


def teardown_module():
    if WORKSPACE_TEST_DIR.exists():
        shutil.rmtree(WORKSPACE_TEST_DIR, ignore_errors=True)


def test_tier0_digest_and_typing():
    async def _run():
        db_file = WORKSPACE_TEST_DIR / "test_memory_v2.db"
        diary_dir = WORKSPACE_TEST_DIR / "test_diary_v2"
        store = SQLiteMemoryStore(db_path=str(db_file), diary_dir=str(diary_dir))
        await store.initialize()

        try:
            r1 = Fact(content="Никогда не шутить про удаление файлов и персонажей", kind="rule", category="rules", importance=1.0)
            m1 = Fact(content="Первый поцелуй Егора и Моники состоялся 12 февраля 2021 года", kind="milestone", category="milestones", importance=0.95)
            p1 = Fact(content="Игрок любит зеленый чай с жасмином", kind="preference", category="preferences", importance=0.8)
            f1 = Fact(content="Игрок пишет бэкенд на Python и FastAPI", kind="fact", category="career", importance=0.7)

            await store.remember_fact(r1)
            await store.remember_fact(m1)
            await store.remember_fact(p1)
            await store.remember_fact(f1)

            digest = await store.get_tier0_digest(max_tokens=500)
            assert "[Постоянная память и правила (Tier-0)]:" in digest
            assert "[rule]" in digest
            assert "[milestone]" in digest
            assert "[preference]" in digest
            assert "Никогда не шутить про удаление" in digest
        finally:
            await store.close()

    asyncio.run(_run())


def test_supersede_and_retract():
    async def _run():
        db_file = WORKSPACE_TEST_DIR / "test_memory_v2_sr.db"
        diary_dir = WORKSPACE_TEST_DIR / "test_diary_v2_sr"
        store = SQLiteMemoryStore(db_path=str(db_file), diary_dir=str(diary_dir))
        await store.initialize()

        try:
            old_fact = Fact(content="Игрок пьет черный чай", kind="preference", category="preferences", importance=0.8, cue="чай")
            old_id = await store.remember_fact(old_fact)

            new_fact = Fact(content="Игрок перестал пить чай и теперь пьет кофе", kind="preference", category="preferences", importance=0.85, cue="чай")
            new_id = await store.supersede_fact(old_id, new_fact)

            recalled = await store.recall_facts(query="чай", limit=5)
            active_contents = [item.fact.content for item in recalled if item.fact.status == "active"]
            assert "Игрок перестал пить чай и теперь пьет кофе" in active_contents
            assert "Игрок пьет черный чай" not in active_contents

            err_fact = Fact(content="Игрок ненавидит стихи", kind="fact", category="general", importance=0.5)
            err_id = await store.remember_fact(err_fact)
            ok = await store.retract_fact(err_id, reason="игрок пошутил / сарказм")
            assert ok is True

            digest = await store.get_tier0_digest()
            assert "[⚠retracted]" in digest
            assert "игрок пошутил / сарказм" in digest
        finally:
            await store.close()

    asyncio.run(_run())


def test_topics_indexing_and_suggest():
    async def _run():
        db_file = WORKSPACE_TEST_DIR / "test_memory_v2_tp.db"
        diary_dir = WORKSPACE_TEST_DIR / "test_diary_v2_tp"
        store = SQLiteMemoryStore(db_path=str(db_file), diary_dir=str(diary_dir))
        await store.initialize()

        try:
            t1 = TopicItem(
                label="monika_coffee_talk",
                prompt="Поговорить о кофе",
                category="interests",
                source_file="game/script-topics.rpy",
                is_submod=False,
                dialogue_summary="Моника рассуждает о вкусе кофе и утренней бодрости.",
                keywords=["кофе", "напиток", "бодрость"]
            )
            t2 = TopicItem(
                label="extra_cyberpunk_mod",
                prompt="Обсудить Cyberpunk",
                category="games",
                source_file="game/Submods/TiredGeek/topics.rpy",
                is_submod=True,
                submod_name="TiredGeek",
                dialogue_summary="Разговор о Найт-Сити и аугментациях.",
                keywords=["киберпанк", "игры", "будущее"]
            )

            await store.save_topic(t1)
            await store.save_topic(t2)

            suggested = await store.get_suggested_topics(limit=5)
            assert len(suggested) == 2
            prompts = [t.prompt for t in suggested]
            assert "Поговорить о кофе" in prompts
            assert "Обсудить Cyberpunk" in prompts
        finally:
            await store.close()

    asyncio.run(_run())


def test_expression_parser_segments_and_actions():
    parser = ExpressionParser()

    raw_response = (
        "[e:1eua] Привет, милый! Я так рада снова тебя видеть. "
        "[e:1ekbfa] Знаешь, я только что думала о нашем первом дне... "
        "[action:kiss] [e:1lubfb] Я так люблю тебя, Егор! [action:hug]"
    )

    segments, actions, triggers = parser.parse_segments(raw_response)

    assert len(segments) == 3
    assert segments[0]["expression"] == "1eua"
    assert "Привет, милый!" in segments[0]["text"]

    assert segments[1]["expression"] == "1ekbfa"
    assert "Знаешь, я только что думала" in segments[1]["text"]

    assert segments[2]["expression"] == "1lubfb"
    assert "Я так люблю тебя" in segments[2]["text"]

    assert "kiss" in actions
    assert "hug" in actions
