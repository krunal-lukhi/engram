"""Durable ingest graph with an agentic relevance gate (PLAN.md §4/§5/§5.7).

    START -> enrich -> classify -> (route) -> extract | skip -> END

Every capture flows through here. The `classify` node is the relevance gate:
it decides whether the capture is genuine learning material (per the user's
learning profile) and routes accordingly. Noise is recorded but never turned
into knowledge/cards, so the knowledge base stays clean.

Checkpointed in SQLite (thread_id = ingest:{capture_id}) so a crash mid-ingest
resumes from the last node.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from sqlmodel import select

from app import processing
from app.db import get_session
from app.graphs.checkpointer import get_checkpointer
from app.models import Capture

logger = logging.getLogger(__name__)


class IngestState(TypedDict, total=False):
    capture_id: int
    is_learning: bool
    category: str
    reason: str


def _enrich(state: IngestState) -> IngestState:
    processing.enrich_capture(state["capture_id"])
    return {}


def _classify(state: IngestState) -> IngestState:
    # Snapshot fields, then classify without holding a session (slow LLM call).
    with get_session() as s:
        cap = s.get(Capture, state["capture_id"])
        if cap is None:
            return {"is_learning": False, "category": "", "reason": "missing"}
        snap = SimpleNamespace(
            id=cap.id, url=cap.url, title=cap.title, raw_text=cap.raw_text, type=cap.type
        )
    res = processing.classify_capture(snap)
    with get_session() as s:
        cap = s.get(Capture, state["capture_id"])
        if cap is not None:
            cap.is_learning = res["is_learning"]
            cap.category = res["category"]
            cap.filter_reason = res["reason"]
            s.add(cap)
            s.commit()
    return res


def _route(state: IngestState) -> str:
    return "extract" if state.get("is_learning") else "skip"


def _extract(state: IngestState) -> IngestState:
    processing.extract_and_store(state["capture_id"])
    return {}


def _skip(state: IngestState) -> IngestState:
    processing.mark_filtered(
        state["capture_id"], state.get("category", ""), state.get("reason", "")
    )
    return {}


def build_ingest_graph():
    g = StateGraph(IngestState)
    g.add_node("enrich", _enrich)
    g.add_node("classify", _classify)
    g.add_node("extract", _extract)
    g.add_node("skip", _skip)
    g.add_edge(START, "enrich")
    g.add_edge("enrich", "classify")
    g.add_conditional_edges("classify", _route, {"extract": "extract", "skip": "skip"})
    g.add_edge("extract", END)
    g.add_edge("skip", END)
    return g.compile(checkpointer=get_checkpointer())


_graph = None


def _get():
    global _graph
    if _graph is None:
        _graph = build_ingest_graph()
    return _graph


def run_ingest(capture_id: int) -> None:
    _get().invoke(
        {"capture_id": capture_id},
        config={"configurable": {"thread_id": f"ingest:{capture_id}"}},
    )


def process_pending(limit: int = 50) -> int:
    """Run the ingest graph for captures not yet processed."""
    with get_session() as s:
        ids = [
            c.id
            for c in s.exec(
                select(Capture).where(Capture.processed_at == None).limit(limit)  # noqa: E711
            ).all()
        ]
    count = 0
    for cid in ids:
        try:
            run_ingest(cid)
            count += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("ingest failed for capture %s: %s", cid, exc)
    return count
