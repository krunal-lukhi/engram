"""sqlite-vec vector store (PLAN.md §5.5).

Three virtual tables live in the same SQLite file, keyed by the matching
relational row id (via rowid): documents, knowledge items, topics. Used for
semantic dedup, topic resolution/merging, and knowledge retrieval/search.

Degrades to a no-op if sqlite-vec didn't load.
"""

from __future__ import annotations

import logging

from app.db import engine, vec_available

logger = logging.getLogger(__name__)

DIM = 768  # nomic-embed-text / mock provider dimension

TABLES = ("vec_documents", "vec_knowledge_items", "vec_topics")


def _serialize(vec: list[float]) -> bytes:
    import sqlite_vec

    return sqlite_vec.serialize_float32(vec)


def init_vec_tables() -> None:
    if not vec_available():
        logger.info("sqlite-vec unavailable; vector tables skipped")
        return
    with engine.begin() as conn:
        for tbl in TABLES:
            conn.exec_driver_sql(
                f"CREATE VIRTUAL TABLE IF NOT EXISTS {tbl} "
                f"USING vec0(embedding float[{DIM}] distance_metric=cosine)"
            )
    logger.info("sqlite-vec tables ready: %s", ", ".join(TABLES))


# NOTE: these operate on the CALLER'S session connection, so vector writes share
# the same transaction as the surrounding ORM writes. Using a separate
# engine.begin() here would open a second connection to the same SQLite file and
# self-deadlock against an open ORM write transaction.


def upsert(session, table: str, rowid: int, vec: list[float]) -> None:
    if not vec_available() or not vec:
        return
    blob = _serialize(vec)
    conn = session.connection()
    conn.exec_driver_sql(f"DELETE FROM {table} WHERE rowid = ?", (rowid,))
    conn.exec_driver_sql(
        f"INSERT INTO {table}(rowid, embedding) VALUES (?, ?)", (rowid, blob)
    )


def delete(session, table: str, rowid: int) -> None:
    if not vec_available():
        return
    session.connection().exec_driver_sql(
        f"DELETE FROM {table} WHERE rowid = ?", (rowid,)
    )


def search(session, table: str, vec: list[float], k: int = 5) -> list[tuple[int, float]]:
    """Return [(rowid, cosine_distance)] nearest neighbours (smaller = closer)."""
    if not vec_available() or not vec:
        return []
    blob = _serialize(vec)
    rows = session.connection().exec_driver_sql(
        f"SELECT rowid, distance FROM {table} "
        f"WHERE embedding MATCH ? ORDER BY distance LIMIT ?",
        (blob, k),
    ).fetchall()
    return [(int(r[0]), float(r[1])) for r in rows]
