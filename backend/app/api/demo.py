"""Demo-graph endpoints that prove the durability spine works.

    POST /demo/start   -> runs until the human-approval interrupt; returns the gate
    POST /demo/resume  -> resumes the paused run from its checkpoint
    GET  /demo/state   -> inspect checkpointed state for a thread

Try it: start a run (note thread_id), then resume with approve=true/false.
Because state is checkpointed in SQLite, a run can be resumed even after the
server restarts.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import APIRouter
from langgraph.types import Command
from pydantic import BaseModel

from app.graphs.demo import build_demo_graph
from app.runs import create_run, set_status, set_status_by_thread

router = APIRouter(prefix="/demo", tags=["demo"])


class StartRequest(BaseModel):
    topic: str = "retrieval-augmented generation"


class ResumeRequest(BaseModel):
    thread_id: str
    approve: bool


def _config(thread_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": thread_id}}


def _interrupt_payload(result: dict[str, Any]) -> Optional[dict[str, Any]]:
    intr = result.get("__interrupt__")
    if not intr:
        return None
    item = intr[0]
    return getattr(item, "value", item)


@router.post("/start")
def start(req: StartRequest) -> dict[str, Any]:
    thread_id = f"demo:{uuid.uuid4().hex[:12]}"
    run = create_run("demo", thread_id, {"topic": req.topic})
    graph = build_demo_graph()
    result = graph.invoke({"topic": req.topic, "steps": []}, config=_config(thread_id))

    gate = _interrupt_payload(result)
    if gate is not None:
        set_status(run.id, "interrupted")
        return {
            "thread_id": thread_id,
            "run_id": run.id,
            "status": "interrupted",
            "awaiting_human": gate,
        }
    set_status(run.id, "done")
    return {"thread_id": thread_id, "run_id": run.id, "status": "done", "state": result}


@router.post("/resume")
def resume(req: ResumeRequest) -> dict[str, Any]:
    graph = build_demo_graph()
    result = graph.invoke(Command(resume=req.approve), config=_config(req.thread_id))
    set_status_by_thread(req.thread_id, "done")
    return {"thread_id": req.thread_id, "status": "done", "state": result}


@router.get("/state")
def state(thread_id: str) -> dict[str, Any]:
    graph = build_demo_graph()
    snap = graph.get_state(_config(thread_id))
    return {
        "thread_id": thread_id,
        "values": snap.values,
        "next": list(snap.next),
    }
