"""Periodic review trigger (PLAN.md §7).

APScheduler is only the *trigger*: on cadence it records a durable `quiz` run
when cards are due (the dashboard's HITL/runs index can surface it; WhatsApp
will consume it in Phase 5). It holds no critical state itself.
"""

from __future__ import annotations

import json
import logging

from apscheduler.schedulers.background import BackgroundScheduler
from sqlmodel import select

from app.db import get_session
from app.models import Card, Run, utcnow

logger = logging.getLogger(__name__)

_scheduler: BackgroundScheduler | None = None

# Cadence for review sessions (minutes). Kept short-ish for a local tool;
# real deployments would set e.g. twice daily.
REVIEW_INTERVAL_MINUTES = 360


def review_tick() -> None:
    now = utcnow()
    with get_session() as s:
        due = [c for c in s.exec(select(Card)).all() if c.due_at <= now]
        if not due:
            logger.info("review tick: no cards due")
            return
        run = Run(
            kind="quiz",
            thread_id=f"quiz:{now.strftime('%Y%m%d%H%M')}",
            status="pending",
            payload_json=json.dumps({"due_count": len(due)}),
        )
        s.add(run)
        s.commit()
        logger.info("review tick: %d cards due -> enqueued quiz run %s", len(due), run.id)


def start_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        return
    _scheduler = BackgroundScheduler(daemon=True)
    _scheduler.add_job(
        review_tick,
        "interval",
        minutes=REVIEW_INTERVAL_MINUTES,
        id="review_tick",
        next_run_time=None,  # don't fire immediately on boot
    )
    _scheduler.start()
    logger.info("scheduler started (review every %d min)", REVIEW_INTERVAL_MINUTES)


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
