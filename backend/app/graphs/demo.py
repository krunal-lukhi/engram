"""A tiny durable graph that exercises the whole durability spine:

    START -> prepare -> [interrupt: human approval] -> finalize -> END

It proves three things end-to-end through SQLite:
  1. State is checkpointed after each node.
  2. `interrupt()` pauses the graph and the pause survives process restart.
  3. Resuming with `Command(resume=...)` continues from the exact checkpoint.

This is the Phase 0 stand-in for the real graphs (ingest, quiz, deep-dive).
"""

from __future__ import annotations

from typing import Optional, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.graphs.checkpointer import get_checkpointer


class DemoState(TypedDict, total=False):
    topic: str
    steps: list[str]
    approved: Optional[bool]
    result: str


def _prepare(state: DemoState) -> DemoState:
    steps = list(state.get("steps", []))
    steps.append("prepared")
    return {"steps": steps}


def _gate(state: DemoState) -> DemoState:
    # Pauses here; the value passed to interrupt() is surfaced to the caller.
    decision = interrupt(
        {
            "question": f"Approve deep dive into '{state.get('topic', '?')}'?",
            "expects": "boolean",
        }
    )
    steps = list(state.get("steps", []))
    steps.append("gated")
    return {"approved": bool(decision), "steps": steps}


def _finalize(state: DemoState) -> DemoState:
    steps = list(state.get("steps", []))
    steps.append("finalized")
    approved = state.get("approved")
    result = (
        f"Deep dive into '{state.get('topic', '?')}' "
        f"{'approved -> committed' if approved else 'declined -> skipped'}"
    )
    return {"result": result, "steps": steps}


def build_demo_graph():
    g = StateGraph(DemoState)
    g.add_node("prepare", _prepare)
    g.add_node("gate", _gate)
    g.add_node("finalize", _finalize)
    g.add_edge(START, "prepare")
    g.add_edge("prepare", "gate")
    g.add_edge("gate", "finalize")
    g.add_edge("finalize", END)
    return g.compile(checkpointer=get_checkpointer())
