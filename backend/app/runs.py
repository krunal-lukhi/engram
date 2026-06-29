"""Durable-run bookkeeping + startup recovery (PLAN.md §5.7).

`runs` is the human-readable index over LangGraph's checkpoint tables. On boot
we resume any non-terminal runs from their last checkpoint.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

from sqlmodel import select

from app.db import get_session
from app.models import Run, utcnow

logger = logging.getLogger(__name__)

TERMINAL = {"done", "failed"}


def create_run(kind: str, thread_id: str, payload: dict[str, Any] | None = None) -> Run:
    with get_session() as s:
        run = Run(
            kind=kind,
            thread_id=thread_id,
            status="running",
            payload_json=json.dumps(payload or {}),
        )
        s.add(run)
        s.commit()
        s.refresh(run)
        return run


def set_status(run_id: int, status: str, error: Optional[str] = None) -> None:
    with get_session() as s:
        run = s.get(Run, run_id)
        if run is None:
            return
        run.status = status
        run.error = error
        run.updated_at = utcnow()
        s.add(run)
        s.commit()


def set_status_by_thread(thread_id: str, status: str, error: Optional[str] = None) -> None:
    with get_session() as s:
        run = s.exec(select(Run).where(Run.thread_id == thread_id)).first()
        if run is None:
            return
        run.status = status
        run.error = error
        run.updated_at = utcnow()
        s.add(run)
        s.commit()


def list_resumable() -> list[Run]:
    with get_session() as s:
        stmt = select(Run).where(Run.status.notin_(TERMINAL))  # type: ignore[attr-defined]
        return list(s.exec(stmt).all())


def recover_on_startup() -> int:
    """Log/resume non-terminal runs found at boot.

    Phase 0: report what is resumable (the demo graph can be resumed via its
    checkpoint by thread_id). Later phases re-drive each kind's graph here.
    """
    resumable = list_resumable()
    if resumable:
        logger.info(
            "Startup recovery: %d unfinished run(s) found: %s",
            len(resumable),
            [(r.id, r.kind, r.status, r.thread_id) for r in resumable],
        )
    else:
        logger.info("Startup recovery: no unfinished runs")
    return len(resumable)
