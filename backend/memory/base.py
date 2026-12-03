from abc import ABC, abstractmethod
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
        category: Optional[str] = None
    ) -> List[MemoryItem]:
        """
        Извлекает релевантные факты по комбинированной формуле:
        Score = w_recency * Recency + w_importance * Importance + w_relevance * Relevance
        """
        pass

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
