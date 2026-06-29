"""Relational data model (SQLModel). Mirrors PLAN.md §9.

Vector tables (sqlite-vec) and LangGraph checkpoint tables are managed
separately (see db.py and graphs/checkpointer.py); they are not SQLModel models.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    # Naive UTC: SQLite stores datetimes without tzinfo, so we keep everything
    # naive-UTC to make stored vs. in-memory comparisons (e.g. due_at) consistent.
    return datetime.now(timezone.utc).replace(tzinfo=None)


# --- Capture & knowledge ---------------------------------------------------


class Capture(SQLModel, table=True):
    __tablename__ = "captures"

    id: Optional[int] = Field(default=None, primary_key=True)
    type: str = Field(index=True)  # article | search | llm_chat
    url: str = ""
    title: str = ""
    # client_id = in-extension content hash; unique => idempotent ingest.
    client_id: str = Field(index=True, unique=True)
    content_hash: str = ""
    raw_text: str = ""
    meta_json: str = "{}"
    captured_at: datetime = Field(default_factory=utcnow)
    processed_at: Optional[datetime] = None
    # Relevance gate (PLAN §5): None=unclassified, True=learning, False=noise.
    is_learning: Optional[bool] = Field(default=None, index=True)
    category: str = ""  # e.g. programming, ai-ml, shopping, local-services, social
    filter_reason: str = ""


class Document(SQLModel, table=True):
    __tablename__ = "documents"

    id: Optional[int] = Field(default=None, primary_key=True)
    capture_id: int = Field(foreign_key="captures.id", index=True)
    summary: str = ""
    difficulty: str = ""  # beginner | intermediate | advanced
    created_at: datetime = Field(default_factory=utcnow)


class Topic(SQLModel, table=True):
    __tablename__ = "topics"

    id: Optional[int] = Field(default=None, primary_key=True)
    slug: str = Field(index=True, unique=True)
    name: str = ""
    parent_id: Optional[int] = Field(default=None, foreign_key="topics.id")
    mastery: float = 0.0
    updated_at: datetime = Field(default_factory=utcnow)


class KnowledgeItem(SQLModel, table=True):
    __tablename__ = "knowledge_items"

    id: Optional[int] = Field(default=None, primary_key=True)
    document_id: int = Field(foreign_key="documents.id", index=True)
    concept: str = ""
    explanation: str = ""
    importance: float = 0.5


class Card(SQLModel, table=True):
    __tablename__ = "cards"

    id: Optional[int] = Field(default=None, primary_key=True)
    knowledge_item_id: int = Field(foreign_key="knowledge_items.id", index=True)
    topic_id: Optional[int] = Field(default=None, foreign_key="topics.id", index=True)
    question: str = ""
    answer: str = ""
    type: str = "recall"  # recall | mcq | short_answer
    # SM-2 scheduling fields
    due_at: datetime = Field(default_factory=utcnow, index=True)
    interval: int = 0
    ease: float = 2.5
    reps: int = 0
    lapses: int = 0
    level: str = "core"  # core | advanced
    created_at: datetime = Field(default_factory=utcnow)


class Review(SQLModel, table=True):
    __tablename__ = "reviews"

    id: Optional[int] = Field(default=None, primary_key=True)
    card_id: int = Field(foreign_key="cards.id", index=True)
    rating: Optional[int] = None  # 1=Again .. 4=Easy
    user_answer: str = ""
    graded_score: Optional[float] = None
    channel: str = "dashboard"  # dashboard | whatsapp
    reviewed_at: datetime = Field(default_factory=utcnow)


class StudyNote(SQLModel, table=True):
    """Rich LLM study note for a document: detailed summary + key details,
    caveats, and tradeoffs. One per document."""

    __tablename__ = "study_notes"

    id: Optional[int] = Field(default=None, primary_key=True)
    document_id: int = Field(foreign_key="documents.id", index=True, unique=True)
    detailed_summary: str = ""
    key_points_json: str = "[]"
    caveats_json: str = "[]"
    tradeoffs_json: str = "[]"
    created_at: datetime = Field(default_factory=utcnow)


class TopicLink(SQLModel, table=True):
    __tablename__ = "topic_links"

    id: Optional[int] = Field(default=None, primary_key=True)
    document_id: int = Field(foreign_key="documents.id", index=True)
    topic_id: int = Field(foreign_key="topics.id", index=True)


# --- Durability & control --------------------------------------------------


class Run(SQLModel, table=True):
    """Durable record of every graph flow. Drives startup recovery + retry UI."""

    __tablename__ = "runs"

    id: Optional[int] = Field(default=None, primary_key=True)
    kind: str = Field(index=True)  # ingest | quiz | deepdive | demo
    thread_id: str = Field(index=True)  # LangGraph checkpoint thread id
    status: str = Field(default="pending", index=True)
    # pending | running | interrupted | failed | done
    payload_json: str = "{}"
    error: Optional[str] = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class HitlTask(SQLModel, table=True):
    """A pending human-in-the-loop gate surfaced in the dashboard inbox."""

    __tablename__ = "hitl_tasks"

    id: Optional[int] = Field(default=None, primary_key=True)
    run_id: int = Field(foreign_key="runs.id", index=True)
    kind: str = ""  # deepdive_approval | card_review | capture_confirm
    prompt_json: str = "{}"
    status: str = Field(default="pending", index=True)  # pending | resolved
    response_json: Optional[str] = None
    created_at: datetime = Field(default_factory=utcnow)
    resolved_at: Optional[datetime] = None


class Setting(SQLModel, table=True):
    __tablename__ = "settings"

    key: str = Field(primary_key=True)
    value: str = ""


class WhatsappSession(SQLModel, table=True):
    __tablename__ = "whatsapp_sessions"

    phone: str = Field(primary_key=True)
    state_json: str = "{}"
    updated_at: datetime = Field(default_factory=utcnow)
