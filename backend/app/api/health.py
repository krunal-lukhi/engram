"""Health / readiness endpoint."""

from __future__ import annotations

from fastapi import APIRouter
from sqlmodel import text

from app import __version__
from app.db import get_session, vec_available
from app.llm import get_provider
from app.runs import list_resumable

router = APIRouter(tags=["system"])


@router.get("/health")
def health() -> dict:
    db_ok = True
    try:
        with get_session() as s:
            s.exec(text("SELECT 1"))
    except Exception:
        db_ok = False

    return {
        "status": "ok" if db_ok else "degraded",
        "version": __version__,
        "db_ok": db_ok,
        "sqlite_vec": vec_available(),
        "llm": get_provider().health(),
        "resumable_runs": len(list_resumable()),
    }
