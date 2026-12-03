import json
import logging
import re
from typing import List, Optional, Tuple, Dict, Any
from backend.memory.base import MemoryStore
from backend.memory.models import Fact, CoreMemoryBlock, Episode

logger = logging.getLogger("monika.consolidator")


class MemoryConsolidator:
    """
    Модуль двухфазной консолидации памяти Моники (Архитектура dsh-automemory):
    - Фаза 1: Быстрая эвристическая экстракция правил, предпочтений, вех и фактов.
    - Фаза 2: Асинхронный фоновый LLM-анализ хода для глубокой семантической классификации,
      выявления обещаний (rule), смены предпочтений (supersedes) и опровержения ошибок (retract).
    """

    # Шаблоны: (regex, category, kind, importance)
    PATTERNS: List[Tuple[str, str, str, float]] = [
        # Rules require an explicit promise or boundary, never a plain
        # "я никогда не ..." statement, which is the player's own habit.
        (r"(?:пообещай(?:\s+мне)?|обещай|мы\s+договорились|договорились|не\s+смей)\s+([^.,!?;\n]+)", "rules", "rule", 0.95),
        (r"(?:я\s+запрещаю|мне\s+нельзя)\s+([^.,!?;\n]+)", "rules", "rule", 0.9),

        # Памятные события, вехи отношений (kind="milestone")
        (r"(?:помнишь\s+как\s+мы|наш\s+первый|в\s+тот\s+день\s+когда|мы\s+с\s+тобой\s+вместе\s+уже)\s+([^.,!?;\n]+)", "milestones", "milestone", 0.9),
        (r"(?:годовщин|поцеловались|подарил\s+кольцо|наше\s+свидание)\s+([^.,!?;\n]+)", "milestones", "milestone", 0.85),

        # Предпочтения и антипатии (kind="preference")
        (r"(?:я\s+люблю|мне\s+нравится|обожаю|мой\s+любимый|моя\s+любимая)\s+([^.,!?;\n]+)", "preferences", "preference", 0.8),
        (r"(?:я\s+не\s+люблю|терпеть\s+не\s+могу|ненавижу|мне\s+не\s+нравится)\s+([^.,!?;\n]+)", "preferences", "preference", 0.8),
        (r"(?:я\s+больше\s+не\s+люблю|я\s+перестал\s+любить)\s+([^.,!?;\n]+)", "preferences", "preference", 0.85),

        # Предпочтения и табу в близости / фетиши
        (r"(?:мой\s+фетиш|мне\s+нравится\s+в\s+сексе|меня\s+заводит|меня\s+возбуждает|обожаю\s+когда\s+ты)\s+([^.,!?;\n]+)", "intimacy_pref", "preference", 0.85),
        (r"(?:моё\s+табу|мое\s+табу|в\s+сексе\s+не\s+люблю|не\s+нравится\s+фетиш|не\s+люблю\s+бондаж|не\s+люблю\s+фут-фетиш)\s*([^.,!?;\n]*)", "intimacy_taboo", "rule", 0.9),

        # Деятельность, работа, игры и увлечения (kind="fact")
        (r"(?:я\s+играю\s+в|прохожу|купил\s+игру)\s+([^.,!?;\n]+)", "interests", "fact", 0.65),
        (r"(?:я\s+учу|изучаю|пишу\s+на|занимаюсь|программирую\s+на)\s+([^.,!?;\n]+)", "skills", "fact", 0.7),
        (r"(?:я\s+работаю|я\s+по\s+профессии|моя\s+работа)\s+([^.,!?;\n]+)", "career", "fact", 0.8),
        (r"(?:меня\s+зовут|моё\s+имя|зови\s+меня)\s+([А-Яа-яA-Za-z]+)", "identity", "fact", 0.95),
    ]

    def __init__(self, memory_store: MemoryStore):
        self.store = memory_store

    def extract_facts_heuristic(self, text: str) -> List[Fact]:
        """Эвристическое извлечение фактов из текста реплики игрока."""
        facts: List[Fact] = []
        clauses = re.split(r'[,;!?\n]+|\s+(?:и|а|но|а\s+также)\s+', text.strip())

        for clause in clauses:
            clause = clause.strip()
            if not clause:
                continue

            for pattern, category, kind, importance in self.PATTERNS:
                m = re.search(pattern, clause, re.IGNORECASE)
                if m:
                    value = m.group(1).strip()
                    if 2 <= len(value) <= 120:
                        fact_content = f"Игрок: {m.group(0).strip()}"
                        tags = [category, kind] + [w.lower() for w in re.findall(r'\b[a-zA-Zа-яА-Я0-9_]{3,}\b', value)]
                        facts.append(
                            Fact(
                                content=fact_content,
                                category=category,
                                kind=kind,
                                importance=importance,
                                confidence=0.9,
                                source="dialogue_heuristic",
                                cue=value[:40],
                                tags=list(set(tags))
                            )
                        )
                    break

        return facts

    async def extract_facts_llm_async(
        self,
        user_message: str,
        monika_reply: str,
        llm_client: Any
    ) -> List[Fact]:
        """
        Фоновая глубокая экстракция фактов через LLM (JSON Schema):
        Определяет истинные договоренности (rule), вкусы (preference), вехи (milestone)
        и ситуации, когда новое утверждение опровергает старое.
        """
        if not llm_client:
            return self.extract_facts_heuristic(user_message)

        prompt = f"""Проанализируй диалоговый ход между игроком и Моникой.
Извлеки долговременные знания об игроке и их договоренностях в формате JSON.
Строгие типы (kind):
- 'rule': обязательные правила, обещания, договоренности, границы и табу (например: "пообещай не шутить про удаление").
- 'preference': вкусы, симпатии и антипатии (чай/кофе, музыка, стиль, игры).
- 'milestone': важные даты, памятные события отношений с Моникой.
- 'fact': устойчивые факты из жизни игрока (работа, учеба, город, питомцы).

Реплика игрока: "{user_message}"
Ответ Моники: "{monika_reply}"

Верни ТОЛЬКО валидный JSON без разметки markdown:
{{
  "facts": [
    {{
      "content": "краткая емкая формулировка факта от 3-го лица",
      "kind": "rule|preference|milestone|fact",
      "category": "preferences|rules|milestones|interests|career|identity",
      "importance": 0.8,
      "cue": "ключевое слово/якорь"
    }}
  ]
}}
Если новых долговременных фактов нет, верни {{"facts": []}}.
"""
        try:
            raw_resp = await llm_client.generate(
                [{"role": "user", "content": prompt}],
                temperature=0.1,
                max_tokens=900
            )
            # Очистка от markdown блоков ```json ... ```
            clean_json = re.sub(r'^```json\s*|\s*```$', '', raw_resp.strip(), flags=re.IGNORECASE)
            data = json.loads(clean_json)
            facts_list = data.get("facts", [])
            extracted: List[Fact] = []

            for item in facts_list:
                content = str(item.get("content", "")).strip()
                if not content or len(content) < 4:
                    continue

                kind = str(item.get("kind", "fact")).lower()
                if kind not in ("rule", "preference", "fact", "milestone", "todo"):
                    kind = "fact"

                cat = str(item.get("category", "general"))
                imp = float(item.get("importance", 0.7))
                cue = str(item.get("cue", "")) or content[:30]

                extracted.append(
                    Fact(
                        content=content,
                        category=cat,
                        kind=kind,
                        importance=max(0.1, min(1.0, imp)),
                        confidence=0.95,
                        source="llm_extraction",
                        cue=cue,
                        tags=[cat, kind]
                    )
                )

            if extracted:
                return extracted
        except Exception as e:
            logger.debug(f"LLM fact extraction fallback to heuristic: {e}")

        return self.extract_facts_heuristic(user_message)

    async def process_turn(
        self,
        user_message: str,
        monika_reply: str,
        player_name: Optional[str] = None,
        affection: Optional[float] = None,
        llm_client: Optional[Any] = None
    ) -> List[str]:
        """
        Обрабатывает завершённый диалоговый ход:
        1. Извлекает факты (LLM или эвристика).
        2. Проверяет замещение старых фактов (supersedes).
        3. Сохраняет факты в SQLiteMemoryStore.
        4. Обновляет Core Memory.
        """
        is_nonverbal_marker = (
            user_message.strip().startswith("[") and user_message.strip().endswith("]")
        )
        if is_nonverbal_marker:
            extracted = []
        elif llm_client is not None and len(user_message.strip()) >= 6:
            extracted = await self.extract_facts_llm_async(user_message, monika_reply, llm_client)
        else:
            extracted = self.extract_facts_heuristic(user_message)

        saved_fact_ids: List[str] = []

        active = await self.store.list_active_facts(limit=200)
        for fact in extracted:
            normalized = self._normalize(fact.content)
            duplicate = next(
                (item for item in active if item.kind == fact.kind
                 and self._normalize(item.content) == normalized),
                None,
            )
            if duplicate is not None:
                saved_fact_ids.append(duplicate.id)
                continue

            corrected = self._find_correction(fact, active)
            if corrected is not None:
                try:
                    new_id = await self.store.supersede_fact(corrected.id, fact)
                except ValueError:
                    new_id = await self.store.remember_fact(fact)
                saved_fact_ids.append(new_id)
                active = [item for item in active if item.id != corrected.id]
                continue

            saved_fact_ids.append(await self.store.remember_fact(fact))
            active.insert(0, fact)

        # Core Memory is a projection of active facts, not an append-only log:
        # superseded or retracted statements must disappear from the prompt.
        core = await self.store.get_core_memory()
        updated = False

        if player_name and player_name != core.player_name:
            core.player_name = player_name
            updated = True

        if affection is not None and abs(affection - core.affection_level) > 0.01:
            core.affection_level = affection
            if affection >= 100:
                core.affection_status = "ENAMORED"
            elif affection >= 30:
                core.affection_status = "AFFECTIONATE"
            elif affection >= 0:
                core.affection_status = "NORMAL"
            else:
                core.affection_status = "DISTRESSED"
            updated = True

        memory_facts = await self.store.list_active_facts(
            kinds=["preference", "rule"], limit=16
        )
        # Preserve named base profile keys (MAS import, geolocation, etc.) and
        # synchronize dynamic 8-hex fact keys from active truth.
        preserved_named = {
            k: v
            for k, v in core.active_player_preferences.items()
            if not re.fullmatch(r"[0-9a-f]{8}", str(k))
        }
        dynamic_prefs = {
            fact.id[:8]: fact.content
            for fact in memory_facts
            if fact.source != "MAS_SAVE"
        }
        rebuilt = {**preserved_named, **dynamic_prefs}
        if rebuilt != core.active_player_preferences:
            core.active_player_preferences = rebuilt
            updated = True

        if updated:
            await self.store.update_core_memory(core)

        return saved_fact_ids

    @staticmethod
    def _normalize(text: str) -> str:
        return re.sub(r'\s+', ' ', re.sub(r'[^\wа-яА-ЯёЁ]+', ' ', text.lower())).strip()

    @staticmethod
    def _negated(text: str) -> bool:
        lowered = text.lower()
        return any(marker in lowered for marker in
                   ("не люблю", "ненавижу", "не нравится", "перестал", "больше не", "терпеть не могу"))

    def _find_correction(self, fact: Fact, active: List[Fact]) -> Optional[Fact]:
        """Only an opposite statement about the same object corrects a fact."""
        if fact.kind != "preference":
            return None
        stop = {"игрок", "люблю", "нравится", "не", "больше", "перестал", "любить", "очень"}
        new_terms = set(self._normalize(fact.content).split()) - stop
        if not new_terms:
            return None
        for item in active:
            if item.kind != "preference":
                continue
            if self._negated(item.content) == self._negated(fact.content):
                continue
            old_terms = set(self._normalize(item.content).split()) - stop
            if old_terms and len(new_terms & old_terms) / len(new_terms | old_terms) >= 0.5:
                return item
        return None
