"""Shared LangGraph SqliteSaver checkpointer.

Every durable graph compiles with this checkpointer so state is snapshotted
after each node into SQLite, enabling crash-safe resume (PLAN.md §5.7).
"""

from __future__ import annotations

import logging
import sqlite3

from langgraph.checkpoint.sqlite import SqliteSaver

from app.config import get_settings

logger = logging.getLogger(__name__)

_checkpointer: SqliteSaver | None = None


def get_checkpointer() -> SqliteSaver:
    global _checkpointer
    if _checkpointer is None:
        path = get_settings().checkpoint_db_path
        conn = sqlite3.connect(str(path), check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL;")
        _checkpointer = SqliteSaver(conn)
        _checkpointer.setup()
        logger.info("LangGraph checkpointer ready at %s", path)
    return _checkpointer
