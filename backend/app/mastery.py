"""Per-topic mastery + weak-area (Focus) computation (PLAN.md §6).

Mastery blends how well-rehearsed a topic's cards are (SM-2 reps, minus lapses)
with recent answer accuracy. Recomputed after each review.
"""

from __future__ import annotations

from datetime import timedelta

from sqlmodel import Session, select

from app.models import Card, KnowledgeItem, Review, Topic, TopicLink, utcnow


def _card_strength(card: Card) -> float:
    base = min(1.0, card.reps / 4.0)
    return max(0.0, base - 0.1 * card.lapses)


def _topic_card_ids(session: Session, topic_id: int) -> list[int]:
    # Cards directly tagged with the topic...
    ids = {
        c.id
        for c in session.exec(select(Card).where(Card.topic_id == topic_id)).all()
    }
    # ...plus cards whose document is linked to the topic.
    doc_ids = {
        l.document_id
        for l in session.exec(
            select(TopicLink).where(TopicLink.topic_id == topic_id)
        ).all()
    }
    if doc_ids:
        items = session.exec(
            select(KnowledgeItem).where(KnowledgeItem.document_id.in_(doc_ids))  # type: ignore[attr-defined]
        ).all()
        item_ids = {it.id for it in items}
        for c in session.exec(select(Card)).all():
            if c.knowledge_item_id in item_ids:
                ids.add(c.id)
    return list(ids)


def recompute_topic_mastery(session: Session, topic_id: int) -> float:
    topic = session.get(Topic, topic_id)
    if topic is None:
        return 0.0
    card_ids = _topic_card_ids(session, topic_id)
    if not card_ids:
        topic.mastery = 0.0
        session.add(topic)
        session.commit()
        return 0.0

    cards = [session.get(Card, cid) for cid in card_ids]
    cards = [c for c in cards if c is not None]
    mean_strength = sum(_card_strength(c) for c in cards) / len(cards)

    # Recent accuracy from graded reviews on these cards.
    reviews = session.exec(
        select(Review).where(Review.card_id.in_(card_ids))  # type: ignore[attr-defined]
    ).all()
    scored = [r.graded_score for r in reviews if r.graded_score is not None]
    mean_acc = sum(scored) / len(scored) if scored else 0.0

    mastery = round(0.6 * mean_strength + 0.4 * mean_acc, 3)
    topic.mastery = mastery
    topic.updated_at = utcnow()
    session.add(topic)
    session.commit()
    return mastery


def recompute_for_card(session: Session, card: Card) -> None:
    if card.topic_id:
        recompute_topic_mastery(session, card.topic_id)


def focus_list(session: Session, limit: int = 10) -> list[dict]:
    """Weak areas: low mastery and/or overdue cards bubble up."""
    now = utcnow()
    topics = session.exec(select(Topic)).all()
    out = []
    for t in topics:
        card_ids = _topic_card_ids(session, t.id)
        if not card_ids:
            continue
        due = 0
        for cid in card_ids:
            c = session.get(Card, cid)
            if c and c.due_at <= now:
                due += 1
        out.append(
            {
                "id": t.id,
                "slug": t.slug,
                "name": t.name,
                "mastery": round(t.mastery, 2),
                "cards": len(card_ids),
                "due": due,
            }
        )
    # Weakest first; within that, most overdue first.
    out.sort(key=lambda x: (x["mastery"], -x["due"]))
    return out[:limit]
