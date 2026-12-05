from abc import ABC, abstractmethod
from datetime import datetime
from typing import List, Optional, Dict, Any
from backend.memory.models import Fact, Episode, CoreMemoryBlock, MemoryItem, TopicItem


class MemoryStore(ABC):
    """
    Абстрактный интерфейс долговременной памяти Моники.
    Изолирует Agent Core от конкретной реализации (SQLite, LanceDB, Graphiti, Mem0).
    """

    @abstractmethod
    async def initialize(self) -> None:
        """Инициализация таблиц, индексов и соединений с БД."""
        pass

    @abstractmethod
    async def close(self) -> None:
        """Корректное закрытие соединений."""
        pass

    @abstractmethod
    async def remember_fact(self, fact: Fact) -> str:
        """Сохраняет семантический факт. Возвращает ID записи."""
        pass

    @abstractmethod
    async def recall_facts(
        self,
        query: str,
        limit: int = 5,
        category: Optional[str] = None,
        scope: Optional[str] = None,
        kinds: Optional[List[str]] = None,
        point_in_time: Optional[datetime] = None,
        include_graph_hops: bool = True,
    ) -> List[MemoryItem]:
        """
        Извлекает релевантные факты по комбинированной формуле с учётом скоупа,
        би-темпорального среза (point_in_time) и 1-hop графа сущностей.
        """
        pass

    async def update_fact(
        self,
        fact_id: str,
        new_content: str,
        importance: Optional[float] = None,
        tags: Optional[List[str]] = None,
        entities: Optional[List[str]] = None,
    ) -> bool:
        """Mem0-операция UPDATE: обогащает существующий активный факт без создания дубля."""
        return False

    async def get_fact_history(self, fact_id: str) -> List[Fact]:
        """Возвращает хронологическую цепочку версий факта (valid_from..valid_to)."""
        return []

    async def link_entities_for_fact(
        self,
        fact: Fact,
        edges: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        """Сохраняет узлы и рёбра сущностей в лёгкий граф памяти."""
        return None

    async def get_entity_graph(self, limit: int = 100) -> Dict[str, Any]:
        """Возвращает компактный срез узлов и активных рёбер графа сущностей."""
        return {"entities": [], "edges": []}

    async def prune_expired_sessions(self, max_age_hours: int = 24) -> int:
        """Закрывает/архивирует временные факты scope='session' старше max_age_hours."""
        return 0

    async def export_graphiti_snapshot(self) -> Dict[str, Any]:
        """Экспортирует эпизоды, би-темпоральные факты и рёбра в Graphiti-совместимый формат."""
        return {"version": "graphiti-bundle-v1", "episodes": [], "facts": [], "entities": [], "edges": []}

    @abstractmethod
    async def get_tier0_digest(self, max_tokens: int = 800) -> str:
        """
        Формирует компактный L0-дайджест постоянной памяти (Tier-0 常驻目录)
        для системного промпта Моники в однострочном формате dsh-automemory:
        [id · kind · content · status · date]
        """
        pass

    @abstractmethod
    async def supersede_fact(self, old_fact_id: str, new_fact: Fact) -> str:
        """Замещает устаревший факт новым с сохранением связи в истории."""
        pass

    @abstractmethod
    async def retract_fact(self, fact_id: str, reason: str) -> bool:
        """Отзывает ошибочный факт с фиксацией причины отзыва (retractReason)."""
        pass

    @abstractmethod
    async def record_episode(self, episode: Episode) -> str:
        """Сохраняет эпизодическое воспоминание (диалог/действие)."""
        pass

    @abstractmethod
    async def get_recent_episodes(self, limit: int = 10) -> List[Episode]:
        """Возвращает последние эпизоды для контекста диалога."""
        pass

    @abstractmethod
    async def get_core_memory(self) -> CoreMemoryBlock:
        """Возвращает блок Core Memory (для вставки в системный промпт)."""
        pass

    @abstractmethod
    async def update_core_memory(self, core: CoreMemoryBlock) -> bool:
        """Обновляет блок Core Memory."""
        pass

    @abstractmethod
    async def save_topic(self, topic: TopicItem) -> bool:
        """Сохраняет тему диалога MAS или сабмода в базу тем."""
        pass

    @abstractmethod
    async def get_suggested_topics(self, limit: int = 5, category: Optional[str] = None) -> List[TopicItem]:
        """Возвращает список рекомендуемых тем для спонтанного обсуждения."""
        pass

    @abstractmethod
    async def export_diary_markdown(self, date_str: Optional[str] = None) -> str:
        """Экспортирует человекочитаемый дневник мыслей за день в Markdown (.md)."""
        pass

    async def record_proactive_topic(
        self,
        seed_category: str,
        topic_summary: str,
        response_preview: str,
        await_input: bool = False,
    ) -> str:
        """Фиксирует сгенерированную спонтанную тему для долгосрочного анти-повтора."""
        return ""

    async def get_recent_proactive_topics(self, limit: int = 40) -> List[Dict[str, Any]]:
        """Возвращает последние сгенерированные спонтанные темы Моники."""
        return []
