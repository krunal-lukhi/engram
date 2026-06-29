"""Spaced-repetition review endpoints (PLAN.md §7/§8 — dashboard channel).

Each answer is graded (LLM for free-text, or self-rated), the card is
rescheduled via SM-2, a Review row is recorded, and topic mastery is
recomputed — all in one committed transaction, so nothing is lost.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlmodel import select

from app import mastery, srs
from app.db import get_session
from app.llm import get_provider
from app.models import Card, KnowledgeItem, Review, Topic, TopicLink, utcnow

router = APIRouter(prefix="/review", tags=["review"])


class DueCard(BaseModel):
    id: int
    question: str
    topic: Optional[str] = None
    topic_id: Optional[int] = None
    due_at: str
    level: str = "core"


class AnswerRequest(BaseModel):
    card_id: int
    user_answer: Optional[str] = None
    rating: Optional[int] = None  # 1..4 self-rating (overrides grading)


class AnswerResponse(BaseModel):
    card_id: int
    correct_answer: str
    graded_score: Optional[float] = None
    feedback: str = ""
    rating: int
    next_due_days: int
    topic_mastery: Optional[float] = None


_GRADE_SCHEMA = {
    "type": "object",
    "required": ["score", "feedback"],
    "properties": {
        "score": {"type": "number"},
        "feedback": {"type": "string"},
    },
}


def _grade(question: str, expected: str, user_answer: str) -> tuple[float, str]:
    provider = get_provider()
    system = (
        "You grade a learner's answer against the expected answer. Return a "
        "score from 0 to 1 (1 = fully correct) and one sentence of feedback."
    )
    user = f"QUESTION: {question}\nEXPECTED: {expected}\nLEARNER ANSWER: {user_answer}"
    # One retry: the model can return an empty/partial object on a cold start
    # (while it's still loading), so we try again before giving up.
    last_exc = None
    for _ in range(2):
        try:
            out = provider.complete(system, user, _GRADE_SCHEMA)
            if isinstance(out, dict) and ("score" in out or "feedback" in out):
                score = float(out.get("score", 0) or 0)
                return max(0.0, min(1.0, score)), str(out.get("feedback", ""))
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
    if last_exc is not None:
        return 0.0, f"(grading unavailable: {last_exc})"
    return 0.0, "(could not grade — try again)"


def _maybe_enqueue_deepdive(topic_id: int, topic_mastery: Optional[float]) -> None:
    """When a topic crosses the mastery threshold, kick off a deep dive (once)."""
    import logging

    from app.api.deepdive import DEEPDIVE_THRESHOLD, has_active_deepdive, start_deepdive

    if topic_mastery is None or topic_mastery < DEEPDIVE_THRESHOLD:
        return
    if has_active_deepdive(topic_id):
        return
    try:
        start_deepdive(topic_id)
        logging.getLogger("learning_assistant").info(
            "auto-enqueued deep dive for mastered topic %s (mastery=%.2f)",
            topic_id, topic_mastery,
        )
    except Exception as exc:  # noqa: BLE001
        logging.getLogger("learning_assistant").warning("deep dive enqueue failed: %s", exc)


def _topic_card_ids(s, topic_id: int) -> set[int]:
    """All card ids belonging to a topic (directly tagged or via its documents)."""
    ids = {c.id for c in s.exec(select(Card).where(Card.topic_id == topic_id)).all()}
    doc_ids = {
        l.document_id
        for l in s.exec(select(TopicLink).where(TopicLink.topic_id == topic_id)).all()
    }
    if doc_ids:
        item_ids = {
            it.id
            for it in s.exec(
                select(KnowledgeItem).where(KnowledgeItem.document_id.in_(doc_ids))  # type: ignore[attr-defined]
            ).all()
        }
        for c in s.exec(select(Card)).all():
            if c.knowledge_item_id in item_ids:
                ids.add(c.id)
    return ids


@router.get("/due", response_model=list[DueCard])
def due(limit: int = 20, topic: Optional[str] = None, practice: bool = False) -> list[DueCard]:
    """Cards to quiz on.

    - default: only due cards, across all topics.
    - topic=slug: restrict to one topic.
    - practice=true: include not-yet-due cards too (study a topic on demand).
    """
    now = utcnow()
    with get_session() as s:
        allowed: Optional[set[int]] = None
        if topic:
            t = s.exec(select(Topic).where(Topic.slug == topic)).first()
            if t is None:
                return []
            allowed = _topic_card_ids(s, t.id)
            if not allowed:
                return []

        stmt = select(Card)
        if not practice:
            stmt = stmt.where(Card.due_at <= now)
        stmt = stmt.order_by(Card.due_at)
        cards = s.exec(stmt).all()

        out = []
        for c in cards:
            if allowed is not None and c.id not in allowed:
                continue
            tname = None
            if c.topic_id:
                t = s.get(Topic, c.topic_id)
                tname = t.name if t else None
            out.append(
                DueCard(
                    id=c.id,
                    question=c.question,
                    topic=tname,
                    topic_id=c.topic_id,
                    due_at=c.due_at.isoformat(),
                    level=c.level,
                )
            )
            if len(out) >= limit:
                break
        return out


@router.get("/stats")
def stats() -> dict:
    now = utcnow()
    with get_session() as s:
        all_cards = s.exec(select(Card)).all()
        due_count = sum(1 for c in all_cards if c.due_at <= now)
        reviews = s.exec(select(Review)).all()
        return {
            "total_cards": len(all_cards),
            "due_now": due_count,
            "reviews_done": len(reviews),
        }


@router.post("/answer", response_model=AnswerResponse)
def answer(req: AnswerRequest) -> AnswerResponse:
    with get_session() as s:
        card = s.get(Card, req.card_id)
        if card is None:
            raise HTTPException(404, "card not found")

        graded_score: Optional[float] = None
        feedback = ""
        if req.rating is not None:
            rating = max(1, min(4, req.rating))
        else:
            graded_score, feedback = _grade(
                card.question, card.answer, req.user_answer or ""
            )
            rating = srs.rating_from_score(graded_score)

        s.add(
            Review(
                card_id=card.id,
                rating=rating,
                user_answer=req.user_answer or "",
                graded_score=graded_score,
                channel="dashboard",
            )
        )
        srs.schedule(card, rating)
        s.add(card)
        s.commit()
        s.refresh(card)

        topic_mastery = None
        if card.topic_id:
            topic_mastery = mastery.recompute_topic_mastery(s, card.topic_id)
            _maybe_enqueue_deepdive(card.topic_id, topic_mastery)

        return AnswerResponse(
            card_id=card.id,
            correct_answer=card.answer,
            graded_score=graded_score,
            feedback=feedback,
            rating=rating,
            next_due_days=card.interval,
            topic_mastery=topic_mastery,
        )
