from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any, Literal
from datetime import datetime, timezone
import uuid


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Fact(BaseModel):
    """Семантический факт о пользователе или мире с поддержкой архитектуры dsh-automemory."""
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    content: str
    category: str = "general"  # preferences, relationships, knowledge, system
    kind: Literal["rule", "preference", "fact", "milestone", "todo", "topic_ref"] = "fact"
    importance: float = Field(default=0.5, ge=0.0, le=1.0)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    source: str = "dialogue"   # dialogue, web, perception, user_input, mas_save, submod
    created_at: datetime = Field(default_factory=utc_now)
    last_accessed: datetime = Field(default_factory=utc_now)
    status: Literal["active", "superseded", "retracted"] = "active"
    superseded_by: Optional[str] = None  # ID нового факта, если этот устарел/замещен
    retract_reason: Optional[str] = None # Причина отзыва (почему факт был ошибкой/сарказмом)
    cue: Optional[str] = None            # Поисковый якорь или ключевое событие
    tags: List[str] = Field(default_factory=list)


class Episode(BaseModel):
    """Эпизодическое воспоминание (диалоговая сессия / событие)."""
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: datetime = Field(default_factory=utc_now)
    summary: str
    user_input_raw: Optional[str] = None
    agent_response_raw: Optional[str] = None
    emotion: Optional[str] = None
    mas_expression: Optional[str] = None
    location: str = "spaceroom"
    metadata: Dict[str, Any] = Field(default_factory=dict)


class TopicItem(BaseModel):
    """Элемент каталога тем диалогов MAS и установленных сабмодов."""
    label: str
    prompt: str
    category: str = "general"
    source_file: str
    is_submod: bool = False
    submod_name: Optional[str] = None
    dialogue_summary: Optional[str] = None
    dialogue_lines: List[str] = Field(default_factory=list)
    keywords: List[str] = Field(default_factory=list)
    last_discussed_at: Optional[datetime] = None


class CoreMemoryBlock(BaseModel):
    """Letta-style блок оперативной памяти (всегда в промпте)."""
    player_name: str = "Player"
    affection_level: float = 0.0
    affection_status: str = "NORMAL"
    monika_mood: str = "happy"
    key_relationship_facts: List[str] = Field(default_factory=list)
    active_player_preferences: Dict[str, str] = Field(default_factory=dict)
    last_updated: datetime = Field(default_factory=utc_now)


class MemoryItem(BaseModel):
    """Результат извлечения воспоминания со скорингом."""
    fact: Fact
    score: float
    recency_score: float
    importance_score: float
    relevance_score: float
