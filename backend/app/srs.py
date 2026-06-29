"""SM-2 spaced-repetition scheduling (PLAN.md §7).

Ratings: 1=Again, 2=Hard, 3=Good, 4=Easy. Mutates the card's schedule fields
in place and returns it. FSRS can replace this behind the same interface later.
"""

from __future__ import annotations

from datetime import timedelta

from app.models import Card, utcnow

# SM-2 "quality" mapping for non-failing answers.
_QUALITY = {2: 3, 3: 4, 4: 5}


def schedule(card: Card, rating: int) -> Card:
    rating = max(1, min(4, int(rating)))

    if rating == 1:  # Again — lapse, see it again shortly
        card.reps = 0
        card.lapses += 1
        card.interval = 0
        card.ease = max(1.3, card.ease - 0.20)
        card.due_at = utcnow() + timedelta(minutes=10)
        return card

    q = _QUALITY[rating]
    # Standard SM-2 ease update.
    card.ease = max(1.3, card.ease + (0.1 - (5 - q) * (0.08 + (5 - q) * 0.02)))
    card.reps += 1
    if card.reps == 1:
        card.interval = 1
    elif card.reps == 2:
        card.interval = 6
    else:
        card.interval = max(1, round(card.interval * card.ease))
    card.due_at = utcnow() + timedelta(days=card.interval)
    return card


def rating_from_score(score: float) -> int:
    """Map an LLM grade (0..1) to an SM-2 rating."""
    if score >= 0.9:
        return 4
    if score >= 0.7:
        return 3
    if score >= 0.4:
        return 2
    return 1
