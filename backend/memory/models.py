from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any, Literal
from datetime import datetime, timezone
import uuid


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Fact(BaseModel):
    """Семантический факт о пользователе или мире (Memory v3: Mem0 + MineContext + би-темпоральность)."""
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    content: str
    category: str = "general"  # preferences, relationships, knowledge, system
    kind: Literal[
        "rule", "preference", "fact", "milestone", "todo", "topic_ref",
        "intent", "procedural",
    ] = "fact"
    scope: Literal["user", "agent", "session"] = "user"
    importance: float = Field(default=0.5, ge=0.0, le=1.0)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    source: str = "dialogue"   # dialogue, web, perception, user_input, mas_save, submod
    created_at: datetime = Field(default_factory=utc_now)
    last_accessed: datetime = Field(default_factory=utc_now)
    valid_from: datetime = Field(default_factory=utc_now)
    valid_to: Optional[datetime] = None
    invalidated_at: Optional[datetime] = None
    status: Literal["active", "superseded", "retracted"] = "active"
    superseded_by: Optional[str] = None  # ID нового факта, если этот устарел/замещен
    retract_reason: Optional[str] = None # Причина отзыва (почему факт был ошибкой/сарказмом)
    cue: Optional[str] = None            # Поисковый якорь или ключевое событие
    tags: List[str] = Field(default_factory=list)
    entities: List[str] = Field(default_factory=list)


class EntityNode(BaseModel):
    """Узел сущности лёгкого 1-hop графа памяти (Graphiti-ready)."""
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    canonical_name: str
    display_name: str
    entity_type: str = "concept"  # person|game|project|place|device|concept
    aliases: List[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)


class EntityEdge(BaseModel):
    """Би-темпоральное ребро связи между двумя сущностями, привязанное к факту."""
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    source_entity: str
    target_entity: str
    relation: str
    fact_id: Optional[str] = None
    valid_from: datetime = Field(default_factory=utc_now)
    valid_to: Optional[datetime] = None
    weight: float = Field(default=1.0, ge=0.0, le=5.0)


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
    graph_boost: float = 0.0
