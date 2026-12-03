"""Autonomous topics use the model, not a rotation of scripted subjects."""
import asyncio
from unittest.mock import AsyncMock

from backend.agent.loop import AgentLoop
from backend.agent.prompts import format_proactive_prompt
from backend.memory.models import CoreMemoryBlock, Episode, TopicItem


def make_prompt(history=None):
    return format_proactive_prompt(
        player_name="Егор", affection=1234, core_memory=CoreMemoryBlock(),
        relevant_facts=[], history=history or [],
    )


def test_prompt_requests_free_topic_without_scripted_angle():
    prompt = make_prompt()
    body = prompt[0]["content"]
    assert "Самостоятельно придумай конкретную тему" in body
    assert "Нет заданного списка тем" in body
    assert "Не сочиняй реплики за игрока" in body
    assert "Текущая тема:" not in body
    assert "ТЕМА, КОТОРУЮ СТОИТ ВСПОМНИТЬ" not in body
    assert "сама придумай новую тему" in prompt[-1]["content"]


def test_novelty_context_is_broader_than_dialogue_window_and_bounded():
    history = [Episode(summary="эпизод", agent_response_raw="Уникальная мысль %02d." % i)
               for i in range(25)]
    prompt = make_prompt(history)
    body = prompt[0]["content"]
    assert "Уникальная мысль 04." not in body
    assert "Уникальная мысль 05." in body
    assert "Уникальная мысль 24." in body
    assert len([m for m in prompt if m["role"] == "assistant"]) == 6


def test_connection_failures_do_not_become_conversation_context():
    prompt = make_prompt([Episode(summary="ошибка", agent_response_raw="небольшие помехи в канале связи")])
    assert "небольшие помехи в канале связи" not in str(prompt)


def test_discussed_topic_rotates_to_the_back(tmp_path):
    # The catalog remains available for explicit browsing, not autonomous speech.
    from backend.memory.sqlite_store import SQLiteMemoryStore

    async def check():
        store = SQLiteMemoryStore(str(tmp_path / "topics.db"), str(tmp_path / "diary"))
        await store.initialize()
        try:
            for label in ("first", "second"):
                await store.save_topic(TopicItem(
                    label=label, prompt="Тема %s" % label, category="general",
                    source_file="game/topics.rpy",
                ))
            await store.mark_topic_discussed("first")
            suggested = await store.get_suggested_topics(limit=2)
            assert [topic.label for topic in suggested] == ["second", "first"]
        finally:
            await store.close()

    asyncio.run(check())


def test_proactive_does_not_select_or_mark_catalog_topics():
    store = AsyncMock()
    store.get_core_memory.return_value = CoreMemoryBlock(player_name="Егор", affection_level=1234)
    store.get_tier0_digest.return_value = ""
    store.recall_facts.return_value = []
    store.get_recent_episodes.return_value = [Episode(
        summary="прошлая беседа", user_input_raw="Обсудим мосты?",
        agent_response_raw="Мне интересны подвесные мосты.",
    )]
    store.get_recent_proactive_topics.return_value = []
    store.record_proactive_topic.return_value = "pt-1"
    store.record_episode.return_value = "ep"
    llm = AsyncMock()
    llm.generate.return_value = "[topic:Север на картах] [e:1eua] Почему у карт север сверху? [trigger:input:ask]"
    loop = AgentLoop(store, llm, consolidator=AsyncMock())

    result = asyncio.run(loop.generate_proactive_thought())
    store.get_suggested_topics.assert_not_awaited()
    store.mark_topic_discussed.assert_not_awaited()
    store.get_recent_episodes.assert_awaited_once_with(limit=20)
    store.record_proactive_topic.assert_awaited_once()
    assert "подвесные мосты" in store.recall_facts.await_args.kwargs["query"]
    llm.generate.assert_awaited_once()
    assert result["await_input"] is True
    assert "север сверху" in result["response"]
    episode = store.record_episode.await_args.args[0]
    assert episode.metadata["proactive"] is True
    assert episode.agent_response_raw == result["response"]


def test_generated_thought_survives_restart_and_anchors_real_reply(tmp_path):
    from backend.memory.sqlite_store import SQLiteMemoryStore

    async def check():
        db = str(tmp_path / "autonomous.db")
        diary = str(tmp_path / "diary")
        first = SQLiteMemoryStore(db, diary)
        await first.initialize()
        llm = AsyncMock()
        llm.generate.return_value = "[e:1wuo] Почему на картах север сверху? [trigger:input:ask]"
        loop = AgentLoop(first, llm, consolidator=AsyncMock())
        try:
            await loop.generate_proactive_thought()
        finally:
            await first.close()

        second = SQLiteMemoryStore(db, diary)
        await second.initialize()
        llm2 = AsyncMock()
        llm2.generate.return_value = "[e:1eua] Это скорее привычка картографов."
        loop2 = AgentLoop(second, llm2, consolidator=AsyncMock())
        try:
            await loop2.handle_message("Может быть, это просто привычка?")
            messages = llm2.generate.await_args.args[0]
            assert any(m["role"] == "assistant" and "север сверху" in m["content"] for m in messages)
            assert messages[-1]["content"] == "Может быть, это просто привычка?"
            await loop2.generate_proactive_thought()
            system = llm2.generate.await_args.args[0][0]["content"]
            assert "север сверху" in system
            assert "НЕДАВНИЕ РАЗГОВОРЫ: НЕ ПОВТОРЯТЬ" in system
        finally:
            await loop2.shutdown()
            await second.close()

    asyncio.run(check())


def test_proactive_topic_journal_records_and_rotates_seeds(tmp_path):
    from backend.memory.sqlite_store import SQLiteMemoryStore

    async def check():
        store = SQLiteMemoryStore(str(tmp_path / "journal.db"), str(tmp_path / "diary"))
        await store.initialize()
        try:
            tid = await store.record_proactive_topic(
                seed_category="science_paradox",
                topic_summary="Парадокс Ферми",
                response_preview="Где все инопланетяне?",
                await_input=False,
            )
            assert tid
            topics = await store.get_recent_proactive_topics(limit=10)
            assert len(topics) == 1
            assert topics[0]["topic_summary"] == "Парадокс Ферми"
            assert topics[0]["seed_category"] == "science_paradox"
        finally:
            await store.close()

    asyncio.run(check())
