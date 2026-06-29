"""Database engine, schema init, and sqlite-vec loading.

In Phase 0 we create the relational schema and verify sqlite-vec can load.
The vector virtual tables (vec_documents, vec_knowledge_items, vec_topics)
come online in Phase 2.
"""

from __future__ import annotations

import logging
import sqlite3

from sqlalchemy import event
from sqlmodel import Session, SQLModel, create_engine

from app import models  # noqa: F401  (ensure models are registered on metadata)
from app.config import get_settings

logger = logging.getLogger(__name__)

_settings = get_settings()
_sqlite_url = f"sqlite:///{_settings.db_path}"

# check_same_thread=False so the engine can be used across FastAPI's threadpool.
engine = create_engine(
    _sqlite_url,
    echo=False,
    connect_args={"check_same_thread": False},
)


@event.listens_for(engine, "connect")
def _on_connect(dbapi_conn, _record):  # pragma: no cover - thin glue
    """Enable WAL (durability/concurrency) and load sqlite-vec if available."""
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL;")
    cur.execute("PRAGMA foreign_keys=ON;")
    # Wait for a lock instead of failing immediately (WAL + concurrency).
    cur.execute("PRAGMA busy_timeout=15000;")
    cur.close()
    _try_load_sqlite_vec(dbapi_conn)


_vec_loaded: bool | None = None


def _try_load_sqlite_vec(dbapi_conn: sqlite3.Connection) -> None:
    global _vec_loaded
    try:
        import sqlite_vec

        dbapi_conn.enable_load_extension(True)
        sqlite_vec.load(dbapi_conn)
        dbapi_conn.enable_load_extension(False)
        if _vec_loaded is not True:
            logger.info("sqlite-vec extension loaded")
        _vec_loaded = True
    except Exception as exc:  # pragma: no cover - environment dependent
        if _vec_loaded is None:
            logger.warning("sqlite-vec not loaded (vectors disabled until Phase 2): %s", exc)
        _vec_loaded = False


def vec_available() -> bool:
    return bool(_vec_loaded)


def _migrate_add_columns() -> None:
    """Lightweight migration: SQLite create_all won't ALTER existing tables, so
    add any newly-introduced columns to existing tables here. Idempotent."""
    wanted = {
        "captures": [
            ("is_learning", "BOOLEAN"),
            ("category", "VARCHAR DEFAULT ''"),
            ("filter_reason", "VARCHAR DEFAULT ''"),
        ],
    }
    with engine.begin() as conn:
        for table, cols in wanted.items():
            existing = {
                row[1]
                for row in conn.exec_driver_sql(f"PRAGMA table_info({table})").fetchall()
            }
            for name, decl in cols:
                if name not in existing:
                    conn.exec_driver_sql(
                        f"ALTER TABLE {table} ADD COLUMN {name} {decl}"
                    )
                    logger.info("migration: added %s.%s", table, name)


def init_db() -> None:
    """Create all relational tables. Idempotent."""
    _settings.ensure_dirs()
    SQLModel.metadata.create_all(engine)
    _migrate_add_columns()
    logger.info("Relational schema ready at %s", _settings.db_path)


def get_session() -> Session:
    return Session(engine)
