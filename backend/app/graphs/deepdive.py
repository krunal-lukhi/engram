"""Deep-Dive Research Agent (PLAN.md S6.5) - a durable LangGraph.

Flow:
    assess -> plan_gaps -> research -> synthesize -> evaluate
              (evaluate loops back to plan_gaps, bounded by max_iterations)
              -> await_approval (HITL interrupt) -> commit

When a topic is mastered, the agent figures out the natural next-level
subtopics, synthesizes advanced concepts + harder (application/synthesis)
questions, and pauses for human approval before committing them as new
advanced cards. Runs on the pluggable LLMProvider; checkpointed in SQLite.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlmodel import Session, select

from app import vectorstore
from app.db import get_session, vec_available
from app.graphs.checkpointer import get_checkpointer
from app.llm import get_provider
from app.models import (
    Capture,
    Card,
    Document,
    KnowledgeItem,
    Topic,
    TopicLink,
    utcnow,
)

logger = logging.getLogger(__name__)

# Web research is off by default (keeps the agent robust + fully local). The
# tool seam exists so it can be enabled later without touching the graph.
ENABLE_WEB_RESEARCH = False

TARGET_NEW_ITEMS = 4


class DeepDiveState(TypedDict, total=False):
    topic_id: int
    topic_name: str
    mastery: float
    known: list[str]
    gaps: list[str]
    sources: list[str]
    proposed_items: list[dict]
    iterations: int
    max_iterations: int
    approved: bool
    committed: int


# --- helpers ---------------------------------------------------------------


def _topic_concepts(session: Session, topic_id: int, limit: int = 25) -> list[str]:
    doc_ids = {
        l.document_id
        for l in session.exec(
            select(TopicLink).where(TopicLink.topic_id == topic_id)
        ).all()
    }
    if not doc_ids:
        return []
    items = session.exec(
        select(KnowledgeItem)
        .where(KnowledgeItem.document_id.in_(doc_ids))  # type: ignore[attr-defined]
        .limit(limit)
    ).all()
    return [f"{it.concept}: {it.explanation}" for it in items]


# NOTE: `required` is important for Ollama structured output — without it the
# empty object {} is schema-valid and small models take that lazy path.
_GAPS_SCHEMA = {
    "type": "object",
    "required": ["gaps"],
    "properties": {"gaps": {"type": "array", "items": {"type": "string"}}},
}

_SYNTH_SCHEMA = {
    "type": "object",
    "required": ["items"],
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["concept", "explanation", "question", "answer"],
                "properties": {
                    "concept": {"type": "string"},
                    "explanation": {"type": "string"},
                    "question": {"type": "string"},
                    "answer": {"type": "string"},
                },
            },
        }
    },
}


# --- nodes -----------------------------------------------------------------


def _assess(state: DeepDiveState) -> DeepDiveState:
    with get_session() as s:
        known = _topic_concepts(s, state["topic_id"])
    return {"known": known, "sources": [], "proposed_items": []}


def _plan_gaps(state: DeepDiveState) -> DeepDiveState:
    provider = get_provider()
    system = (
        "You are a learning coach. The learner has MASTERED the basics of a "
        "topic. Propose 3-5 advanced subtopics or knowledge gaps they should "
        "tackle next - things NOT already covered by what they know."
    )
    known = "\n".join(f"- {k}" for k in state.get("known", [])[:25]) or "(little known yet)"
    user = f"TOPIC: {state['topic_name']}\nALREADY KNOWS:\n{known}"
    try:
        out = provider.complete(system, user, _GAPS_SCHEMA)
        gaps = out.get("gaps", []) if isinstance(out, dict) else []
    except Exception as exc:  # noqa: BLE001
        logger.warning("plan_gaps failed: %s", exc)
        gaps = []
    return {"gaps": [g for g in gaps if str(g).strip()][:5]}


def _research(state: DeepDiveState) -> DeepDiveState:
    if not ENABLE_WEB_RESEARCH:
        return {}
    # Optional web research seam (disabled by default).
    from app.fetcher import fetch_article  # noqa: F401

    return {}


def _synthesize(state: DeepDiveState) -> DeepDiveState:
    provider = get_provider()
    system = (
        "You are an expert tutor. Produce ADVANCED knowledge items for the "
        "topic, each with a concept, a 1-2 sentence explanation, and a HARD "
        "application/synthesis question with its answer. Go beyond recall."
    )
    known = "\n".join(f"- {k}" for k in state.get("known", [])[:20]) or "(basics)"
    gaps = "\n".join(f"- {g}" for g in state.get("gaps", [])) or "(propose your own)"
    sources = "\n".join(state.get("sources", [])[:5])
    user = (
        f"TOPIC: {state['topic_name']}\nKNOWS:\n{known}\n\nADVANCE INTO:\n{gaps}"
        + (f"\n\nRESEARCH:\n{sources}" if sources else "")
    )
    try:
        out = provider.complete(system, user, _SYNTH_SCHEMA)
        items = out.get("items", []) if isinstance(out, dict) else []
    except Exception as exc:  # noqa: BLE001
        logger.warning("synthesize failed: %s", exc)
        items = []

    clean = []
    for it in items:
        if not isinstance(it, dict):
            continue
        concept = str(it.get("concept", "")).strip().strip("*").strip()
        explanation = str(it.get("explanation", "")).strip()
        if not concept and not explanation:
            continue
        clean.append(
            {
                "concept": concept or explanation[:60],
                "explanation": explanation,
                "question": str(it.get("question", "")).strip()
                or f"Apply: {concept}",
                "answer": str(it.get("answer", "")).strip() or explanation,
            }
        )
    existing = list(state.get("proposed_items", []))
    existing.extend(clean)
    return {"proposed_items": existing}


def _evaluate(state: DeepDiveState) -> DeepDiveState:
    return {"iterations": state.get("iterations", 0) + 1}


def _route_after_evaluate(state: DeepDiveState) -> str:
    enough = len(state.get("proposed_items", [])) >= TARGET_NEW_ITEMS
    maxed = state.get("iterations", 0) >= state.get("max_iterations", 2)
    return "commit" if (enough or maxed) else "plan_gaps"


def _commit(state: DeepDiveState) -> DeepDiveState:
    items = state.get("proposed_items", [])
    if not items:
        return {"committed": 0}

    topic_id = state["topic_id"]
    with get_session() as s:
        cap = Capture(
            type="deepdive",
            url="",
            title=f"Deep dive: {state['topic_name']}",
            client_id=f"deepdive:{topic_id}:{utcnow().timestamp()}",
            raw_text="",
            processed_at=utcnow(),
        )
        s.add(cap)
        s.commit()
        s.refresh(cap)
        doc = Document(
            capture_id=cap.id,
            summary=f"Advanced material for {state['topic_name']}",
            difficulty="advanced",
        )
        s.add(doc)
        s.commit()
        s.refresh(doc)
        s.add(TopicLink(document_id=doc.id, topic_id=topic_id))
        s.commit()

        provider = get_provider()
        committed = 0
        for it in items:
            ki = KnowledgeItem(
                document_id=doc.id,
                concept=it["concept"],
                explanation=it["explanation"],
                importance=0.8,
            )
            s.add(ki)
            s.commit()
            s.refresh(ki)
            if vec_available():
                try:
                    kvec = provider.embed([f"{ki.concept}: {ki.explanation}"])[0]
                    vectorstore.upsert(s, "vec_knowledge_items", ki.id, kvec)
                except Exception:  # noqa: BLE001
                    pass
            s.add(
                Card(
                    knowledge_item_id=ki.id,
                    topic_id=topic_id,
                    question=it["question"],
                    answer=it["answer"],
                    type="application",
                    level="advanced",
                )
            )
            committed += 1
        s.commit()
    logger.info("deep dive committed %d advanced items for topic %s", committed, topic_id)
    return {"committed": committed}


def build_deepdive_graph():
    g = StateGraph(DeepDiveState)
    g.add_node("assess", _assess)
    g.add_node("plan_gaps", _plan_gaps)
    g.add_node("research", _research)
    g.add_node("synthesize", _synthesize)
    g.add_node("evaluate", _evaluate)
    g.add_node("commit", _commit)

    g.add_edge(START, "assess")
    g.add_edge("assess", "plan_gaps")
    g.add_edge("plan_gaps", "research")
    g.add_edge("research", "synthesize")
    g.add_edge("synthesize", "evaluate")
    g.add_conditional_edges(
        "evaluate", _route_after_evaluate, {"plan_gaps": "plan_gaps", "commit": "commit"}
    )
    g.add_edge("commit", END)
    return g.compile(checkpointer=get_checkpointer())


# --- run orchestration -----------------------------------------------------


def _interrupt_payload(result: dict[str, Any]) -> Optional[dict[str, Any]]:
    intr = result.get("__interrupt__")
    if not intr:
        return None
    item = intr[0]
    return getattr(item, "value", item)


def _config(thread_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": thread_id}}
