import json
import logging
import random
import re
from pathlib import Path
from typing import Tuple, Optional, List, Dict, Any

logger = logging.getLogger("monika.parser")


CURATED_CATEGORY_LABELS: Dict[str, str] = {
    "smile": "тёплая улыбка",
    "happy": "радость",
    "laugh": "смех / веселье",
    "blush": "смущение / румянец",
    "delight": "восторг / воодушевление",
    "smug": "игривость / поддразнивание",
    "shy": "застенчивость",
    "thinking": "задумчивость",
    "gaze": "нежный пристальный взгляд",
    "relaxed": "спокойствие / мечтательность",
    "longing": "нежная тоска / близость",
    "worry": "беспокойство / сочувствие",
    "awkward": "неловкость / растерянность",
    "serious": "серьёзность",
    "surprise": "удивление / любопытство",
    "angry": "лёгкое недовольство / возмущение",
    "neutral": "спокойная речь",
}


class ExpressionParser:
    """
    Парсер выражений лица, мульти-сегментной мимики и действий из ответа LLM.
    Сопоставляет семантику с базой пресетов спрайтов MAS (emotions.json)
    и поддерживает нативные действия MAS ([action:kiss], [action:hug])
    и структурированный JSON-формат диалоговых окон.
    """

    def __init__(self, emotions_file: Optional[Path] = None):
        if emotions_file is None:
            emotions_file = Path(__file__).resolve().parent / "emotions.json"
        self.emotions_file = emotions_file
        self.emotions_data: Dict[str, Any] = {}
        self.code_to_emotion: Dict[str, Dict[str, Any]] = {}
        self.category_to_items: Dict[str, List[Dict[str, Any]]] = {}
        self.default_sprite: str = "1eua"
        self._load_emotions()

    def _load_emotions(self) -> None:
        """Загружает базу эмоций и строит быстрый индекс кодов и категорий."""
        if not self.emotions_file.exists():
            logger.warning(f"Emotions file not found: {self.emotions_file}")
            return

        try:
            with open(self.emotions_file, "r", encoding="utf-8") as f:
                self.emotions_data = json.load(f)

            self.default_sprite = self.emotions_data.get("default_sprite", "1eua")

            # Индексация из categories
            categories = self.emotions_data.get("categories", {})
            for cat_name, items in categories.items():
                if isinstance(items, list):
                    cat_key = str(cat_name).strip().lower()
                    cat_list: List[Dict[str, Any]] = []
                    for item in items:
                        code = item.get("code")
                        if code:
                            entry = {
                                "code": code,
                                "category": cat_key,
                                "ru": item.get("ru", cat_key),
                                "en": item.get("en", cat_key),
                                "weight": item.get("weight", 0.5),
                            }
                            self.code_to_emotion[code] = entry
                            cat_list.append(entry)
                    if cat_list:
                        self.category_to_items[cat_key] = cat_list

            # Дополнительная индексация из all
            all_items = self.emotions_data.get("all", [])
            if isinstance(all_items, list):
                for item in all_items:
                    code = item.get("code")
                    if code and code not in self.code_to_emotion:
                        self.code_to_emotion[code] = {
                            "category": "general",
                            "ru": item.get("ru", "эмоция"),
                            "en": item.get("en", "emotion"),
                            "weight": item.get("weight", 0.5)
                        }

            logger.info(f"Loaded {len(self.code_to_emotion)} valid MAS sprite codes from {self.emotions_file.name}")
        except Exception as e:
            logger.error(f"Failed to load emotions.json: {e}")

    def clean_raw_output(self, text: str) -> str:
        """Предварительная очистка от мета-рассуждений и служебных тегов."""
        if not text:
            return ""
        # 0. Удаление скрытых тегов размышлений <think>...</think>, <thought>...</thought> и утечек DSML
        text = re.sub(r'<(?:think|thought)>[\s\S]*?</(?:think|thought)>', '', text, flags=re.IGNORECASE)
        if 'DSML' in text:
            text = re.sub(
                r'<[^\w>\n]{0,4}DSML[^\w>\n]{0,4}(?:function_)?calls>[\s\S]*?(?:</[^\w>\n]{0,4}DSML[^\w>\n]{0,4}(?:function_)?calls>|$)',
                '',
                text,
                flags=re.IGNORECASE,
            )
            text = re.sub(r'</?[^\w>\n]{0,4}DSML[^\w>\n]{0,4}[^>]*>', '', text, flags=re.IGNORECASE)

        # 0.1 Удаление англоязычных мета-рассуждений
        text = re.sub(r'^(?:The user is asking|I notice|Let me just|In this turn)[\s\S]*?(?=(?:\[e:[a-zA-Z0-9_]+\]|[А-Яа-яЁё]))', '', text, flags=re.IGNORECASE)

        # 0.2 Предотвращение зацикливаний повторения слов (stutter loop)
        text = re.sub(r'\b([a-zA-Zа-яА-ЯёЁ]{2,})(?:\s+\1){2,}\b', '', text)
        return text

    def parse(self, text: str) -> Tuple[str, str, str, List[Dict[str, str]]]:
        """
        Классический метод парсинга (для обратной совместимости):
        Возвращает: (clean_text, main_expression, emotion_category, triggers)
        """
        if not text:
            return "", self.default_sprite, "smile", []

        text = self.clean_raw_output(text)
        triggers: List[Dict[str, str]] = []

        # 1. Поиск триггеров окружения [trigger:type:param]
        trigger_matches = re.findall(r'\[trigger:([a-zA-Z0-9_-]+):([a-zA-Z0-9_-]+)\]', text)
        for t_type, t_val in trigger_matches:
            triggers.append({"type": t_type, "value": t_val})

        # 1.1 Поиск действий [action:kiss], [action:weather:rain], [action:minigame:chess]
        action_matches = re.findall(r'\[action:([a-zA-Z0-9_:-]+)\]', text, flags=re.IGNORECASE)
        for act in action_matches:
            triggers.append({"type": "action", "value": act.lower()})

        # 1.2 Поиск явных тегов запроса ответа [ask_input], [await_input], [ask_player]
        if re.search(r'\[(?:ask_input|await_input|ask_player)\]', text, flags=re.IGNORECASE):
            if not any(t.get("type") == "input" and t.get("value") == "ask" for t in triggers):
                triggers.append({"type": "input", "value": "ask"})

        # 2. Поиск основного тега спрайта [e:код]
        expr_match = re.search(r'\[e:([a-zA-Z0-9_]+)\]', text)
        explicit_code: Optional[str] = None
        if expr_match:
            candidate = expr_match.group(1).strip()
            if candidate in self.code_to_emotion:
                explicit_code = candidate
            else:
                logger.warning(f"Unknown MAS sprite code in LLM output: '{candidate}', will use heuristic fallback")

        # 3. Очистка текста от служебных тегов
        clean_text = re.sub(r'\[topic:[^\]]+\]', '', text, flags=re.IGNORECASE)
        clean_text = re.sub(r'\[trigger:[^\]]+\]', '', clean_text)
        clean_text = re.sub(r'\[action:[^\]]+\]', '', clean_text, flags=re.IGNORECASE)
        clean_text = re.sub(r'\[(?:ask_input|await_input|ask_player)\]', '', clean_text, flags=re.IGNORECASE)
        clean_text = re.sub(r'\[e:[^\]]+\]', '', clean_text)
        clean_text = re.sub(r'[ \t]+', ' ', clean_text).strip()

        # 3.1 Если после очистки осталась пустота или нет кириллицы, возвращаем естественный ответ
        if len(clean_text) < 2 or (not any(c in 'абвгдеёжзийклмнопрстуфхцчшщъыьэюя' for c in clean_text.lower())):
            clean_text = "Знаешь, я просто на мгновение задумалась, глядя на тебя... О чём ты сейчас думаешь, милый?"
            explicit_code = "1eua"

        # 4. Определение кода спрайта и категории
        if explicit_code:
            code = explicit_code
            cat_info = self.code_to_emotion.get(code, {"category": "custom"})
            emotion = cat_info.get("category", "custom")
        else:
            code, emotion = self._heuristic_fallback(clean_text)

        return clean_text, code, emotion, triggers

    def extract_topic(self, raw_text: str) -> Optional[str]:
        """Извлекает служебный тег [topic:...] из сырого ответа модели."""
        if not raw_text:
            return None
        match = re.search(r'\[topic:([^\]]+)\]', raw_text, flags=re.IGNORECASE)
        if match:
            summary = re.sub(r'\s+', ' ', match.group(1)).strip()
            if summary:
                return summary[:200]
        return None

    def parse_segments(self, raw_text: str) -> Tuple[List[Dict[str, str]], List[str], List[Dict[str, str]]]:
        """
        Парсит мульти-спрайтовый ответ, разбивая его на смысловые сегменты с отдельными эмоциями.
        Возвращает кортеж:
        (
            segments: [ {"expression": "1eua", "text": "Фрагмент 1"}, ... ],
            actions: [ "kiss", "weather:rain", ... ],
            triggers: [ {"type": "weather", "value": "rain"}, ... ]
        )
        """
        if not raw_text:
            return [{"expression": self.default_sprite, "text": ""}], [], []

        text = self.clean_raw_output(raw_text)

        # 1. Извлекаем действия и триггеры (поддерживая как [action:weather:rain], так и [trigger:weather:rain])
        actions: List[str] = [a.lower() for a in re.findall(r'\[action:([a-zA-Z0-9_:-]+)\]', text, flags=re.IGNORECASE)]
        triggers: List[Dict[str, str]] = []

        trigger_matches = re.findall(r'\[trigger:([a-zA-Z0-9_-]+):([a-zA-Z0-9_-]+)\]', text)
        for t_type, t_val in trigger_matches:
            t_type_low = t_type.lower()
            t_val_low = t_val.lower()
            triggers.append({"type": t_type_low, "value": t_val_low})
            if t_type_low in ("weather", "music", "minigame"):
                actions.append(f"{t_type_low}:{t_val_low}")
            elif t_type_low == "action":
                actions.append(t_val_low)
            elif t_type_low in ("islands", "clothes", "hair"):
                actions.append(t_type_low)

        for act in list(actions):
            if not any(t.get("type") == "action" and t.get("value") == act for t in triggers):
                triggers.append({"type": "action", "value": act})

        if re.search(r'\[(?:ask_input|await_input|ask_player)\]', text, flags=re.IGNORECASE):
            if not any(t.get("type") == "input" and t.get("value") == "ask" for t in triggers):
                triggers.append({"type": "input", "value": "ask"})

        # Очищаем действия и служебные триггеры из текста, оставляя теги [e:код]
        text_for_split = re.sub(r'\[topic:[^\]]+\]', '', text, flags=re.IGNORECASE)
        text_for_split = re.sub(r'\[trigger:[^\]]+\]', '', text_for_split)
        text_for_split = re.sub(r'\[action:[^\]]+\]', '', text_for_split, flags=re.IGNORECASE)
        text_for_split = re.sub(r'\[(?:ask_input|await_input|ask_player)\]', '', text_for_split, flags=re.IGNORECASE)

        # 2. Ищем все теги [e:код] и разбиваем текст
        parts = re.split(r'\[e:([a-zA-Z0-9_]+)\]', text_for_split)
        segments: List[Dict[str, str]] = []
        fallback_line = "Знаешь, я просто на мгновение задумалась, глядя на тебя... О чём ты сейчас думаешь, милый?"

        # Если тегов [e:код] не было вовсе
        if len(parts) == 1:
            clean_single = re.sub(r'[ \t]+', ' ', parts[0]).strip()
            if len(clean_single) < 2 or not any(c in 'абвгдеёжзийклмнопрстуфхцчшщъыьэюя' for c in clean_single.lower()):
                return [{"expression": "1eua", "text": fallback_line}], actions, triggers
            code, _ = self._heuristic_fallback(clean_single)
            return [{"expression": code, "text": clean_single}], actions, triggers

        leading_text = parts[0].strip()
        if leading_text:
            code, _ = self._heuristic_fallback(leading_text)
            segments.append({"expression": code, "text": leading_text})

        i = 1
        while i < len(parts):
            tag_code = parts[i].strip()
            chunk_text = parts[i + 1].strip() if (i + 1) < len(parts) else ""
            clean_chunk = re.sub(r'[ \t]+', ' ', chunk_text).strip()

            if clean_chunk:
                if tag_code in self.code_to_emotion:
                    expr = tag_code
                else:
                    expr, _ = self._heuristic_fallback(clean_chunk)
                segments.append({"expression": expr, "text": clean_chunk})

            i += 2

        joined_segments = " ".join(s["text"] for s in segments).strip()
        if not segments or len(joined_segments) < 2 or not any(c in 'абвгдеёжзийклмнопрстуфхцчшщъыьэюя' for c in joined_segments.lower()):
            return [{"expression": "1eua", "text": fallback_line}], actions, triggers

        return segments, actions, triggers

    def _heuristic_fallback(self, text: str) -> Tuple[str, str]:
        """
        Эвристический подбор спрайта по ключевым словам и тональности.
        """
        lower = text.lower()

        # Смущение / Любовь / Румянец (1ekbfa)
        if any(w in lower for w in ["румян", "смущ", "милый", "люблю тебя", "обожаю тебя", "дорогой", "стесня", "поцелу", "обнять"]):
            return "1ekbfa", "blush"

        # Серьёзность / Грусть / Беспокойство (1ekc)
        if any(w in lower for w in ["грустн", "печаль", "беспоко", "тревож", "сожале", "тяжело"]):
            return "1ekc", "worry"

        # Веселье / Смех / Восхищение (1hua)
        if any(w in lower for w in ["ха-ха", "ахах", "хи-хи", "весело", "здорово", "рада тебя видеть"]) or re.search(r'\bура\b', lower):
            return "1hua", "happy"

        # Задумчивость / Философия (1ekd)
        if any(w in lower for w in ["думаю", "интересно", "размышля", "полагаю", "мне кажется"]) or re.search(r'\bхм\b', lower):
            return "1ekd", "thinking"

        # Удивление / Любопытство (1wuo)
        if any(re.search(rf'\b{re.escape(w)}\b', lower) for w in ["ого", "неужели", "правда", "серьёзно", "ух ты", "вот это да"]):
            return "1wuo", "surprised"

        # Дефолтная добрая теплая улыбка
        return self.default_sprite, "smile"

    @staticmethod
    def is_awaiting_input(triggers: List[Dict[str, str]]) -> bool:
        """Проверяет, содержит ли список триггеров явный запрос ввода от игрока."""
        for t in triggers:
            t_type = str(t.get("type", "")).lower()
            t_val = str(t.get("value", "")).lower()
            if t_type in ("input", "ask") or t_val in ("ask", "input", "player"):
                return True
        return False

    def build_curated_palette_prompt(self, max_per_category: int = 3) -> str:
        """
        Формирует компактную палитру (~35–42 лучших спрайтов по всем 17 категориям emotions.json),
        чтобы LLM могла выбирать точный код или название категории.
        """
        lines = ["Палитра спрайтов MAS (указывай либо точный код, либо имя категории, либо null чтобы не менять спрайт):"]
        for cat_key, ru_label in CURATED_CATEGORY_LABELS.items():
            items = self.category_to_items.get(cat_key, [])
            if not items:
                continue
            codes = [it["code"] for it in items[:max_per_category]]
            lines.append(f"- `{cat_key}` ({ru_label}): {', '.join(codes)}")
        return "\n".join(lines)

    def pick_from_category(
        self,
        category: str,
        recent_sprites: Optional[List[str]] = None,
    ) -> str:
        """Выбирает разнообразный спрайт из категории emotions.json, избегая недавних повторов."""
        cat_key = str(category or "").strip().lower()
        items = self.category_to_items.get(cat_key, [])
        if not items:
            return self.default_sprite
        recent_set = set(recent_sprites or [])
        fresh = [it["code"] for it in items if it["code"] not in recent_set]
        pool = fresh if fresh else [it["code"] for it in items]
        return random.choice(pool)

    def resolve_sprite(
        self,
        requested: Optional[str],
        text: str,
        last_sprite: Optional[str] = None,
        recent_sprites: Optional[List[str]] = None,
    ) -> Tuple[str, bool]:
        """
        Гибридный резолвер спрайта для одного окна диалога.
        Возвращает (sprite_code, keep_expression).
        """
        if requested is None:
            if last_sprite:
                return last_sprite, True
            code, _ = self._heuristic_fallback(text)
            return code, False

        raw = str(requested).strip()
        low = raw.lower()

        # Удержание текущего спрайта
        if low in ("", "null", "none", "keep", "same"):
            if last_sprite:
                return last_sprite, True
            code, _ = self._heuristic_fallback(text)
            return code, False

        # Поддержка формата [e:1eua] внутри JSON-поля на случай, если модель так напишет
        m_tag = re.match(r"^\[e:([a-zA-Z0-9_]+)\]$", raw)
        if m_tag:
            raw = m_tag.group(1)
            low = raw.lower()

        # 1. Точный код из 305 пресетов emotions.json
        if raw in self.code_to_emotion:
            return raw, (raw == last_sprite)
        if low in self.code_to_emotion:
            return low, (low == last_sprite)

        # 2. Название категории эмоции -> свежий код из emotions.json без повторов
        alias_map = {
            "joy": "happy",
            "excited": "delight",
            "playful": "smug",
            "teasing": "smug",
            "sad": "worry",
            "concerned": "worry",
            "surprised": "surprise",
            "embarrassed": "blush",
            "love": "longing",
            "warm": "smile",
            "calm": "relaxed",
            "thoughtful": "thinking",
            "curious": "surprise",
            "annoyed": "angry",
        }
        cat_key = alias_map.get(low, low)
        if cat_key in self.category_to_items:
            picked = self.pick_from_category(cat_key, recent_sprites=recent_sprites)
            return picked, (picked == last_sprite)

        # 3. Неизвестный код -> эвристика по тексту + подбор без повтора
        heur_code, heur_cat = self._heuristic_fallback(text)
        if heur_cat in self.category_to_items and recent_sprites and heur_code in recent_sprites:
            picked = self.pick_from_category(heur_cat, recent_sprites=recent_sprites)
            return picked, (picked == last_sprite)
        return heur_code, (heur_code == last_sprite)

    @staticmethod
    def split_window_text(text: str, max_chars: int = 180) -> List[str]:
        """
        Аккуратно делит реплику на куски <= max_chars по границам предложений или слов.
        Используется как страховка, если модель превысила вместимость одного окна MAS.
        """
        clean = re.sub(r"[ \t]+", " ", (text or "").replace("\r\n", "\n")).strip()
        if not clean:
            return []
        if len(clean) <= max_chars:
            return [clean]

        # Сначала пробуем бить по предложениям
        sentences = re.split(r"(?<=[.!?…~])\s+", clean)
        chunks: List[str] = []
        current = ""

        def _flush():
            nonlocal current
            if current.strip():
                chunks.append(current.strip())
            current = ""

        for sent in sentences:
            sent = sent.strip()
            if not sent:
                continue
            if len(sent) > max_chars:
                _flush()
                # Режем длинное предложение по словам
                words = sent.split(" ")
                buf = ""
                for w in words:
                    if not buf:
                        if len(w) > max_chars:
                            # Жёсткий срез сверхдлинного токена
                            for i in range(0, len(w), max_chars):
                                chunks.append(w[i : i + max_chars])
                        else:
                            buf = w
                    elif len(buf) + 1 + len(w) <= max_chars:
                        buf = buf + " " + w
                    else:
                        chunks.append(buf)
                        buf = w
                if buf:
                    chunks.append(buf)
                continue

            if not current:
                current = sent
            elif len(current) + 1 + len(sent) <= max_chars:
                current = current + " " + sent
            else:
                _flush()
                current = sent
        _flush()
        return chunks

    @staticmethod
    def _extract_json_object(raw_text: str) -> Optional[Dict[str, Any]]:
        """Извлекает JSON-объект из сырого ответа LLM (поддерживает ```json ... ``` обёртки)."""
        if not raw_text:
            return None
        cleaned = re.sub(r"<(?:think|thought)>[\s\S]*?</(?:think|thought)>", "", raw_text, flags=re.IGNORECASE).strip()

        # 1. Прямой парсинг
        candidates: List[str] = [cleaned]
        # 2. Fenced ```json ... ``` блок
        fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, flags=re.IGNORECASE)
        if fence_match:
            candidates.insert(0, fence_match.group(1).strip())
        # 3. Внешние фигурные скобки { ... }
        first_brace = cleaned.find("{")
        last_brace = cleaned.rfind("}")
        if first_brace != -1 and last_brace > first_brace:
            candidates.append(cleaned[first_brace : last_brace + 1])

        for cand in candidates:
            try:
                parsed = json.loads(cand)
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                continue
        return None

    def parse_structured_dialogue(
        self,
        raw_text: str,
        max_window_chars: int = 180,
    ) -> Tuple[List[Dict[str, Any]], List[str], List[Dict[str, str]], Optional[str]]:
        """
        Парсит структурированный JSON-ответ LLM с массивом диалоговых окон:
        {
          "topic": "...",           # опционально (проактивные мысли)
          "dialogues": [
            {"sprite": "1eua" | "blush" | null, "text": "..."}
          ],
          "actions": ["weather:rain", "kiss"],
          "await_input": true
        }
        При ошибке JSON или пустых dialogues прозрачно откатывается на parse_segments()
        с безопасным разбиением окон до max_window_chars.
        Возвращает: (segments, actions, triggers, topic_summary).
        """
        fallback_line = "Знаешь, я просто на мгновение задумалась, глядя на тебя... О чём ты сейчас думаешь?"
        data = self._extract_json_object(raw_text)
        raw_dialogues = None
        if isinstance(data, dict):
            raw_dialogues = data.get("dialogues")
            if raw_dialogues is None:
                raw_dialogues = data.get("segments") or data.get("boxes")

        if not isinstance(data, dict) or not isinstance(raw_dialogues, list) or len(raw_dialogues) == 0:
            # Прозрачный fallback на классический парсер [e:код]
            legacy_segs, actions, triggers = self.parse_segments(raw_text)
            topic = self.extract_topic(raw_text)
            boxed: List[Dict[str, Any]] = []
            last_exp: Optional[str] = None
            for seg in legacy_segs:
                exp = seg.get("expression") or self.default_sprite
                parts = self.split_window_text(seg.get("text", ""), max_chars=max_window_chars)
                for idx, chunk in enumerate(parts):
                    keep = (idx > 0) or (exp == last_exp)
                    boxed.append({"expression": exp, "text": chunk, "keep_expression": keep})
                    last_exp = exp
            if not boxed:
                boxed = [{"expression": self.default_sprite, "text": fallback_line, "keep_expression": False}]
            return boxed, actions, triggers, topic

        # Извлекаем topic
        topic_raw = data.get("topic")
        topic_summary: Optional[str] = None
        if isinstance(topic_raw, str) and topic_raw.strip():
            topic_summary = re.sub(r"\s+", " ", topic_raw).strip()[:200]

        # Извлекаем actions и triggers
        actions: List[str] = []
        triggers: List[Dict[str, str]] = []
        raw_actions = data.get("actions")
        if isinstance(raw_actions, list):
            for act in raw_actions:
                if isinstance(act, str) and act.strip():
                    norm = re.sub(r"^\[(?:action|trigger):|\]$", "", act.strip(), flags=re.IGNORECASE).strip().lower()
                    if norm and norm not in actions:
                        actions.append(norm)
                        triggers.append({"type": "action", "value": norm})

        if bool(data.get("await_input")):
            triggers.append({"type": "input", "value": "ask"})

        # Собираем диалоговые окна с гибридным подбором спрайтов и строгим лимитом длины
        segments: List[Dict[str, Any]] = []
        last_sprite: Optional[str] = None
        recent_sprites: List[str] = []

        for item in raw_dialogues:
            if not isinstance(item, dict):
                continue
            raw_line = str(item.get("text") or "").strip()
            if not raw_line:
                continue
            # Чистим случайные [e:...] / [action:...] внутри текстового поля
            inline_actions = re.findall(r"\[action:([a-zA-Z0-9_:-]+)\]", raw_line, flags=re.IGNORECASE)
            for ia in inline_actions:
                ia_low = ia.lower()
                if ia_low not in actions:
                    actions.append(ia_low)
                    triggers.append({"type": "action", "value": ia_low})
            clean_line = re.sub(r"\[(?:e|action|trigger|topic):[^\]]+\]", "", raw_line, flags=re.IGNORECASE)
            clean_line = re.sub(r"\[(?:ask_input|await_input|ask_player)\]", "", clean_line, flags=re.IGNORECASE)
            clean_line = re.sub(r"[ \t]+", " ", clean_line).strip()
            if not clean_line:
                continue

            requested_sprite = item.get("sprite")
            if requested_sprite is None and "expression" in item:
                requested_sprite = item.get("expression")
            if requested_sprite is None and "emotion" in item:
                requested_sprite = item.get("emotion")

            resolved_code, keep_expr = self.resolve_sprite(
                requested=requested_sprite,
                text=clean_line,
                last_sprite=last_sprite,
                recent_sprites=recent_sprites[-6:],
            )

            chunks = self.split_window_text(clean_line, max_chars=max_window_chars)
            for idx, chunk in enumerate(chunks):
                seg_keep = keep_expr if idx == 0 else True
                segments.append(
                    {
                        "expression": resolved_code,
                        "text": chunk,
                        "keep_expression": seg_keep,
                    }
                )
            last_sprite = resolved_code
            recent_sprites.append(resolved_code)

        joined = " ".join(s["text"] for s in segments).strip()
        if not segments or len(joined) < 2 or not any(c in "абвгдеёжзийклмнопрстуфхцчшщъыьэюя" for c in joined.lower()):
            return (
                [{"expression": self.default_sprite, "text": fallback_line, "keep_expression": False}],
                actions,
                triggers,
                topic_summary,
            )

        return segments, actions, triggers, topic_summary
