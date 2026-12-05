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

        # MineContext: активные цели и планы (kind="intent")
        (r"(?:я\s+планирую|сейчас\s+делаю|хочу\s+сделать|собираюсь|работаю\s+над)\s+([^.,!?;\n]+)", "projects", "intent", 0.75),

        # MineContext: устойчивые привычки и ритм дня (kind="procedural")
        (r"(?:я\s+обычно|каждый\s+вечер|по\s+утрам|по\s+ночам|привык)\s+([^.,!?;\n]+)", "habits", "procedural", 0.72),
    ]

    def __init__(self, memory_store: MemoryStore):
        self.store = memory_store
        self._pending_edges: Dict[str, List[Dict[str, Any]]] = {}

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
        Фаза 1 Mem0-консолидации: извлекает факты, цели (intent), привычки (procedural),
        скоуп (user|agent|session), сущности и связи за 1 LLM-вызов.
        """
        if not llm_client:
            return self.extract_facts_heuristic(user_message)

        prompt = f"""Проанализируй диалоговый ход между игроком и Моникой.
Извлеки долговременные знания в формате JSON.
Типы (kind):
- 'rule': обязательные правила, обещания, договоренности, границы и табу.
- 'preference': вкусы, симпатии и антипатии (еда, музыка, стиль, игры).
- 'milestone': важные даты и вехи отношений с Моникой.
- 'intent': текущие цели, проекты и планы (отличай от постоянных фактов).
- 'procedural': устойчивые привычки, паттерны и режим дня игрока.
- 'fact': устойчивые биографические факты (работа, учеба, город, питомцы, устройства).

Скоупы (scope):
- 'user': факт/предпочтение/цель игрока (по умолчанию).
- 'agent': собственное обещание, мнение или вкус Моники.
- 'session': кратковременный контекст только на сегодня.

Реплика игрока: "{user_message}"
Ответ Моники: "{monika_reply}"

Верни ТОЛЬКО валидный JSON без разметки markdown:
{{
  "facts": [
    {{
      "content": "краткая емкая формулировка от 3-го лица",
      "kind": "rule|preference|milestone|intent|procedural|fact",
      "scope": "user|agent|session",
      "category": "preferences|rules|milestones|interests|career|identity|projects|habits",
      "importance": 0.8,
      "cue": "ключевое слово",
      "entities": ["Сущность1", "Сущность2"],
      "edges": [{{"source": "Игрок", "relation": "связь", "target": "Сущность1"}}]
    }}
  ]
}}
Если новых значимых фактов нет, верни {{"facts": []}}.
"""
        try:
            raw_resp = await llm_client.generate(
                [{"role": "user", "content": prompt}],
                temperature=0.1,
                max_tokens=900
            )
            clean_json = re.sub(r'^```json\s*|\s*```$', '', raw_resp.strip(), flags=re.IGNORECASE)
            data = json.loads(clean_json)
            facts_list = data.get("facts", [])
            extracted: List[Fact] = []
            valid_kinds = ("rule", "preference", "fact", "milestone", "todo", "intent", "procedural")

            for item in facts_list:
                content = str(item.get("content", "")).strip()
                if not content or len(content) < 4:
                    continue

                kind = str(item.get("kind", "fact")).lower().strip()
                if kind not in valid_kinds:
                    kind = "fact"

                scope = str(item.get("scope", "user")).lower().strip()
                if scope not in ("user", "agent", "session"):
                    scope = "user"

                cat = str(item.get("category", "general")).strip()[:48] or "general"
                imp = float(item.get("importance", 0.7))
                cue = str(item.get("cue", "")) or content[:30]
                entities = [
                    str(e).strip()[:60]
                    for e in (item.get("entities") or [])[:4]
                    if str(e).strip()
                ]
                edges = [
                    ed for ed in (item.get("edges") or [])[:4]
                    if isinstance(ed, dict) and ed.get("source") and ed.get("target")
                ]

                fact_obj = Fact(
                    content=content,
                    category=cat,
                    kind=kind,
                    scope=scope,
                    importance=max(0.1, min(1.0, imp)),
                    confidence=0.95,
                    source="llm_extraction",
                    cue=cue,
                    tags=[cat, kind, scope],
                    entities=entities,
                )
                if edges:
                    self._pending_edges[self._normalize(content)] = edges
                extracted.append(fact_obj)

            # Если Фаза 1 осознанно вернула {"facts": []}, не тратим ещё вызов
            if isinstance(facts_list, list):
                return extracted
        except Exception as e:
            logger.debug(f"LLM fact extraction fallback to heuristic: {e}")

        return self.extract_facts_heuristic(user_message)

    async def _top_similar_for_candidate(self, fact: Fact, active: List[Fact], limit: int = 5) -> List[Fact]:
        found: Dict[str, Fact] = {}
        try:
            items = await self.store.recall_facts(fact.content, limit=limit, include_graph_hops=False)
            for it in items or []:
                f = getattr(it, "fact", None)
                if f is not None and f.status == "active":
                    found[f.id] = f
        except Exception:
            pass
        if len(found) < limit:
            cand_terms = set(self._normalize(fact.content).split())
            scored: List[Tuple[float, Fact]] = []
            for item in active:
                if item.id in found:
                    continue
                old_terms = set(self._normalize(item.content).split())
                if not cand_terms or not old_terms:
                    continue
                jac = len(cand_terms & old_terms) / len(cand_terms | old_terms)
                if jac >= 0.2 or item.kind == fact.kind:
                    scored.append((jac + (0.1 if item.kind == fact.kind else 0.0), item))
            scored.sort(key=lambda x: x[0], reverse=True)
            for _, item in scored[: max(0, limit - len(found))]:
                found[item.id] = item
        return list(found.values())[:limit]

    async def _persist_fact_edges(self, fact: Fact) -> None:
        edges = self._pending_edges.pop(self._normalize(fact.content), None)
        if edges and hasattr(self.store, "link_entities_for_fact"):
            try:
                await self.store.link_entities_for_fact(fact, edges=edges)
            except Exception as exc:
                logger.debug("Entity edge linking failed: %s", exc)

    async def consolidate_candidates_llm(
        self,
        candidates: List[Fact],
        active: List[Fact],
        llm_client: Optional[Any] = None,
    ) -> List[str]:
        """
        Фаза 2 Mem0-консолидации: одним пакетным JSON-вызовом решает для каждого кандидата
        ADD | UPDATE | SUPERSEDE | RETRACT | NOOP относительно top-5 похожих активных фактов.
        """
        if not candidates:
            return []

        saved_ids: List[str] = []
        active_list = list(active)
        decisions: Dict[int, Dict[str, Any]] = {}

        if llm_client is not None and active_list:
            cand_blocks: List[Dict[str, Any]] = []
            allowed_target_ids: set = set()
            for idx, cand in enumerate(candidates):
                similar = await self._top_similar_for_candidate(cand, active_list, limit=5)
                for s in similar:
                    allowed_target_ids.add(s.id)
                cand_blocks.append({
                    "idx": idx,
                    "content": cand.content,
                    "kind": cand.kind,
                    "scope": cand.scope,
                    "similar_active": [
                        {"id": s.id, "kind": s.kind, "scope": s.scope, "content": s.content}
                        for s in similar
                    ],
                })

            if allowed_target_ids:
                prompt = (
                    "Сравни новые факты с уже сохранёнными похожими и выбери ровно одно действие на каждый idx:\n"
                    "- ADD: принципиально новый факт;\n"
                    "- UPDATE: уточняет/дополняет старый факт без противоречия (нужны target_id и merged_content);\n"
                    "- SUPERSEDE: старый факт сменился/устарел (нужен target_id);\n"
                    "- RETRACT: игрок опроверг старый факт или назвал ошибкой (нужен target_id и reason);\n"
                    "- NOOP: смысл уже полностью сохранён в target_id.\n\n"
                    f"Входные данные: {json.dumps(cand_blocks, ensure_ascii=False)}\n\n"
                    'Верни ТОЛЬКО JSON: {"decisions": [{"idx": 0, "op": "ADD|UPDATE|SUPERSEDE|RETRACT|NOOP", '
                    '"target_id": null, "merged_content": null, "reason": null}]}'
                )
                try:
                    raw = await llm_client.generate(
                        [{"role": "user", "content": prompt}],
                        temperature=0.05,
                        max_tokens=700,
                    )
                    clean_json = re.sub(r'^```json\s*|\s*```$', '', raw.strip(), flags=re.IGNORECASE)
                    parsed = json.loads(clean_json)
                    for dec in parsed.get("decisions", []):
                        idx_val = dec.get("idx")
                        if isinstance(idx_val, int) and 0 <= idx_val < len(candidates):
                            tid = dec.get("target_id")
                            if tid is not None and tid not in allowed_target_ids:
                                dec["target_id"] = None
                            decisions[idx_val] = dec
                except Exception as exc:
                    logger.debug("Phase 2 LLM consolidation fallback to deterministic: %s", exc)

        for idx, fact in enumerate(candidates):
            dec = decisions.get(idx)
            op = str((dec or {}).get("op") or "").upper().strip()
            target_id = (dec or {}).get("target_id")

            # Детерминированная страховка: точный дубль всегда NOOP
            normalized = self._normalize(fact.content)
            exact_dup = next(
                (item for item in active_list if item.kind == fact.kind and self._normalize(item.content) == normalized),
                None,
            )
            if exact_dup is not None:
                saved_ids.append(exact_dup.id)
                continue

            if op == "NOOP" and target_id:
                saved_ids.append(target_id)
                continue

            if op == "UPDATE" and target_id and hasattr(self.store, "update_fact"):
                merged = str(dec.get("merged_content") or fact.content).strip()
                if await self.store.update_fact(
                    target_id,
                    merged,
                    importance=fact.importance,
                    tags=fact.tags,
                    entities=fact.entities,
                ):
                    await self._persist_fact_edges(fact.model_copy(update={"id": target_id}))
                    saved_ids.append(target_id)
                    continue

            if op == "SUPERSEDE" and target_id:
                try:
                    new_id = await self.store.supersede_fact(target_id, fact)
                    await self._persist_fact_edges(fact)
                    saved_ids.append(new_id)
                    active_list = [item for item in active_list if item.id != target_id]
                    active_list.insert(0, fact)
                    continue
                except ValueError:
                    pass

            if op == "RETRACT" and target_id:
                reason = str(dec.get("reason") or "Опровергнуто в диалоге")[:120]
                if await self.store.retract_fact(target_id, reason):
                    active_list = [item for item in active_list if item.id != target_id]
                    continue

            # Deterministic fallback (used when LLM skipped/absent or op == ADD)
            corrected = self._find_correction(fact, active_list)
            if corrected is not None:
                try:
                    new_id = await self.store.supersede_fact(corrected.id, fact)
                except ValueError:
                    new_id = await self.store.remember_fact(fact)
                await self._persist_fact_edges(fact)
                saved_ids.append(new_id)
                active_list = [item for item in active_list if item.id != corrected.id]
                active_list.insert(0, fact)
                continue

            new_id = await self.store.remember_fact(fact)
            await self._persist_fact_edges(fact)
            saved_ids.append(new_id)
            active_list.insert(0, fact)

        return saved_ids

    async def process_turn(
        self,
        user_message: str,
        monika_reply: str,
        player_name: Optional[str] = None,
        affection: Optional[float] = None,
        llm_client: Optional[Any] = None
    ) -> List[str]:
        """
        Mem0-style 2-фазная обработка завершённого хода (бюджет <= 2 LLM-вызова):
        0 вызовов на пустые/маркерные реплики;
        1 вызов если новых фактов не найдено;
        2 вызова если есть кандидаты для сравнения с памятью.
        """
        stripped = (user_message or "").strip()
        is_nonverbal_marker = stripped.startswith("[") and stripped.endswith("]")
        if is_nonverbal_marker or len(stripped) < 3:
            extracted: List[Fact] = []
        elif llm_client is not None and len(stripped) >= 6:
            extracted = await self.extract_facts_llm_async(user_message, monika_reply, llm_client)
        else:
            extracted = self.extract_facts_heuristic(user_message)

        saved_fact_ids: List[str] = []
        if extracted:
            active = await self.store.list_active_facts(limit=200)
            saved_fact_ids = await self.consolidate_candidates_llm(extracted, active, llm_client=llm_client)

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
            kinds=["preference", "rule", "intent", "procedural"], limit=20
        )
        preserved_named = {
            k: v
            for k, v in core.active_player_preferences.items()
            if not re.fullmatch(r"[0-9a-f]{8}", str(k))
        }
        dynamic_prefs = {
            fact.id[:8]: fact.content
            for fact in memory_facts
            if fact.source != "MAS_SAVE" and fact.scope != "session"
        }
        rebuilt = {**preserved_named, **dynamic_prefs}
        if rebuilt != core.active_player_preferences:
            core.active_player_preferences = rebuilt
            updated = True

        if updated:
            await self.store.update_core_memory(core)

        return saved_fact_ids

    async def consolidate_activity_session(
        self,
        *,
        session_summary: str,
        app_name: str,
        kind: str = "work",
        duration_minutes: float = 0.0,
        llm_client: Optional[Any] = None,
    ) -> List[str]:
        """Превращает завершённую сессию активности ПК в procedural/intent/fact без плодения дублей."""
        clean_app = (app_name or "").strip()[:80]
        clean_sum = (session_summary or "").strip()[:240]
        if not clean_app or duration_minutes < 10.0:
            return []

        fact_kind = "intent" if kind == "work" else ("procedural" if duration_minutes >= 45 else "fact")
        content = f"Игрок работает над проектом в {clean_app}: {clean_sum}" if fact_kind == "intent" else (
            f"Игрок проводит время за {clean_app} ({int(round(duration_minutes))} мин)"
        )
        cand = Fact(
            content=content,
            category="projects" if fact_kind == "intent" else "interests",
            kind=fact_kind,
            scope="user",
            importance=0.65,
            confidence=0.85,
            source="perception_session",
            cue=clean_app[:40],
            tags=[fact_kind, clean_app.lower()],
            entities=[clean_app],
        )
        active = await self.store.list_active_facts(limit=200)
        return await self.consolidate_candidates_llm([cand], active, llm_client=llm_client)

    async def deduplicate_active_facts(
        self,
        llm_client: Optional[Any] = None,
        *,
        dry_run: bool = True,
    ) -> Dict[str, Any]:
        """Находит и (при dry_run=False) склеивает похожие активные факты через supersede_fact/update_fact."""
        active = await self.store.list_active_facts(limit=300)
        stop = {"игрок", "моника", "очень", "всегда", "это", "что", "для"}
        clusters: List[List[Fact]] = []
        used = set()

        def _terms(txt: str) -> set:
            return {w[:max(4, len(w) - 2)] if len(w) >= 5 else w for w in self._normalize(txt).split() if len(w) >= 3} - stop

        for i, f1 in enumerate(active):
            if f1.id in used:
                continue
            t1 = _terms(f1.content)
            if not t1:
                continue
            group = [f1]
            for f2 in active[i + 1:]:
                if f2.id in used or f2.kind != f1.kind or f2.scope != f1.scope:
                    continue
                if self._negated(f1.content) != self._negated(f2.content):
                    continue
                t2 = _terms(f2.content)
                if not t2:
                    continue
                jac = len(t1 & t2) / len(t1 | t2)
                if jac >= 0.55:
                    group.append(f2)
            if len(group) > 1:
                for g in group:
                    used.add(g.id)
                clusters.append(group)

        merged_preview: List[Dict[str, Any]] = []
        applied = 0
        for group in clusters:
            group_sorted = sorted(group, key=lambda x: (x.importance, len(x.content), x.created_at), reverse=True)
            keeper = group_sorted[0]
            dups = group_sorted[1:]
            merged_preview.append({
                "keeper_id": keeper.id,
                "keeper_content": keeper.content,
                "kind": keeper.kind,
                "scope": keeper.scope,
                "duplicates": [{"id": d.id, "content": d.content} for d in dups],
            })
            if not dry_run:
                for d in dups:
                    if await self.store.retract_fact(d.id, f"Дубль объединён с {keeper.id[:8]}"):
                        applied += 1

        return {
            "dry_run": dry_run,
            "clusters_found": len(merged_preview),
            "duplicates_removed": applied,
            "clusters": merged_preview,
        }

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
