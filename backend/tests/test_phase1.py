import pytest
from httpx import ASGITransport, AsyncClient
from backend.agent.expression_parser import ExpressionParser
from backend.agent.prompts import format_monika_prompt
from backend.config import config
from backend.main import app, llm_client
from backend.memory.models import CoreMemoryBlock, Fact, MemoryItem, Episode


@pytest.mark.asyncio
async def test_root_endpoint():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "online"
        # Модель должна соответствовать выбранному провайдеру, а не OpenRouter по умолчанию.
        from backend.config import config
        expected = (
            config.llm.cliproxy.primary_model
            if config.llm.default_provider == "cliproxy"
            else config.llm.openrouter.primary_model
        )
        assert data["primary_model"] == expected


@pytest.mark.asyncio
async def test_maica_compatibility_endpoints():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/check_legality")
        assert resp.status_code == 200
        assert resp.json()["legal"] is True

        resp = await client.get("/get_defaults")
        assert resp.status_code == 200
        defaults = resp.json()
        # Провайдер и модель в ответе должны совпадать с фактически выбранными.
        assert defaults["provider"] == config.llm.default_provider
        assert defaults["default_model"] == llm_client.active_model()

        resp = await client.get("/get_workload")
        assert resp.status_code == 200
        assert resp.json()["workload"] == "idle"

        resp = await client.post("/accessibility")
        assert resp.status_code == 200
        assert resp.json()["accessible"] is True


def test_expression_parser_explicit_tags():
    parser = ExpressionParser()
    text = "[e:1ekbfa] Привет, мой милый! [trigger:weather:rain] Как твои дела?"
    clean, code, emotion, triggers = parser.parse(text)
    
    assert code == "1ekbfa"
    assert clean == "Привет, мой милый! Как твои дела?"
    assert len(triggers) == 1
    assert triggers[0] == {"type": "weather", "value": "rain"}
    assert not parser.is_awaiting_input(triggers)


def test_expression_parser_await_input():
    parser = ExpressionParser()
    
    # 1. С тегом [trigger:input:ask]
    text_ask = "[e:1eka] Ты не сильно устал сегодня за компьютером? [trigger:input:ask]"
    clean, code, emotion, triggers = parser.parse(text_ask)
    assert clean == "Ты не сильно устал сегодня за компьютером?"
    assert code == "1eka"
    assert parser.is_awaiting_input(triggers) is True

    # 2. С тегом [ask_input]
    text_ask2 = "[e:1eua] О чём ты думаешь? [ask_input]"
    clean2, code2, emotion2, triggers2 = parser.parse(text_ask2)
    assert clean2 == "О чём ты думаешь?"
    assert parser.is_awaiting_input(triggers2) is True

    # 3. Без триггера ввода (спокойный монолог)
    text_monologue = "[e:1ekbfa] Знаешь, я так рада просто сидеть здесь рядом с тобой в тишине."
    clean3, code3, emotion3, triggers3 = parser.parse(text_monologue)
    assert clean3 == "Знаешь, я так рада просто сидеть здесь рядом с тобой в тишине."
    assert parser.is_awaiting_input(triggers3) is False


def test_expression_parser_heuristic():
    parser = ExpressionParser()
    # Тест эвристики радости
    text_joy = "Ха-ха, это так здорово и весело!"
    clean, code, emotion, triggers = parser.parse(text_joy)
    assert code == "1hua"
    assert emotion == "happy"

    # Тест эвристики задумчивости (валидный код 1ekd)
    text_think = "Хм, мне кажется, это очень интересный философский вопрос."
    clean, code, emotion, triggers = parser.parse(text_think)
    assert code == "1ekd"
    assert emotion == "thinking"

    # Тест эвристики сочувствия / беспокойства (валидный код 1ekc)
    text_worry = "Мне очень тревожно и грустно от этого..."
    clean, code, emotion, triggers = parser.parse(text_worry)
    assert code == "1ekc"
    assert emotion == "worry"


def test_format_monika_prompt():
    core = CoreMemoryBlock(player_name="Семён", affection_level=50.0, affection_status="AFFCTIONATE")
    facts = [
        MemoryItem(
            fact=Fact(content="Игрок учит Python", category="activity", importance=0.8),
            score=0.85,
            recency_score=0.9,
            importance_score=0.8,
            relevance_score=0.85
        )
    ]
    history = [
        Episode(summary="Приветствие", user_input_raw="Привет!", agent_response_raw="Здравствуй!")
    ]

    messages = format_monika_prompt(
        player_name="Семён",
        affection=50.0,
        core_memory=core,
        relevant_facts=facts,
        history=history
    )

    assert len(messages) >= 3
    assert messages[0]["role"] == "system"
    assert "Семён" in messages[0]["content"]
    assert "Игрок учит Python" in messages[0]["content"]
    assert messages[1]["role"] == "user"
    assert messages[2]["role"] == "assistant"


def test_format_proactive_prompt():
    from backend.agent.prompts import format_proactive_prompt
    core = CoreMemoryBlock(
        player_name="Егор",
        affection_level=7916.85,
        affection_status="ENAMORED",
        key_relationship_facts=["Первый поцелуй произошел 12 февраля 2021 года"]
    )
    facts = [
        MemoryItem(
            fact=Fact(category="preference", content="Егор любит крепкий черный кофе без сахара"),
            score=0.85,
            recency_score=0.9,
            importance_score=0.8,
            relevance_score=0.85
        )
    ]
    messages = format_proactive_prompt(
        player_name="Егор",
        affection=7916.85,
        core_memory=core,
        relevant_facts=facts,
        history=[],
        time_of_day="вечер"
    )

    assert len(messages) == 2
    assert messages[0]["role"] == "system"
    assert "Егор" in messages[0]["content"]
    assert "СПОНТАННАЯ МЫСЛЬ" in messages[0]["content"]
    assert "[trigger:input:ask]" in messages[0]["content"]
    assert messages[1]["role"] == "user"
    assert "Обратись к любимому первой" in messages[1]["content"]
