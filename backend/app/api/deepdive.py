"""Deep-dive research agent endpoints (PLAN.md S6.5).

    POST /deepdive/start     {topic_id}        -> runs to the approval gate
    GET  /deepdive/proposals                   -> pending deep dives (HITL inbox)
    POST /deepdive/resume    {thread_id, approve} -> commit or discard
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException
from langgraph.types import Command
from pydantic import BaseModel
from sqlmodel import desc, select

from app.db import get_session
from app.graphs.deepdive import _config, _interrupt_payload, build_deepdive_graph
from app.models import HitlTask, Run, Topic, utcnow
from app.runs import create_run, set_status, set_status_by_thread

router = APIRouter(prefix="/deepdive", tags=["deepdive"])

# Mastery at/above which a topic is "mastered" enough to deepen.
DEEPDIVE_THRESHOLD = 0.8


class StartRequest(BaseModel):
    topic_id: int


class ResumeRequest(BaseModel):
    thread_id: str
    approve: bool


def has_active_deepdive(topic_id: int) -> bool:
    """Avoid researching the same topic repeatedly."""
    with get_session() as s:
        runs = s.exec(
            select(Run).where(Run.kind == "deepdive")
        ).all()
        for r in runs:
            try:
                payload = json.loads(r.payload_json or "{}")
            except json.JSONDecodeError:
                payload = {}
            if payload.get("topic_id") == topic_id and r.status in (
                "interrupted",
                "running",
                "done",
            ):
                return True
    return False


def start_deepdive(topic_id: int) -> dict[str, Any]:
    with get_session() as s:
        topic = s.get(Topic, topic_id)
        if topic is None:
            raise HTTPException(404, "topic not found")
        topic_name, mastery = topic.name, topic.mastery

    thread_id = f"deepdive:{topic_id}:{uuid.uuid4().hex[:8]}"
    run = create_run("deepdive", thread_id, {"topic_id": topic_id, "topic": topic_name})
    graph = build_deepdive_graph()
    # Runs straight through and auto-commits the advanced knowledge (no approval).
    result = graph.invoke(
        {
            "topic_id": topic_id,
            "topic_name": topic_name,
            "mastery": mastery,
            "iterations": 0,
            "max_iterations": 2,
        },
        config=_config(thread_id),
    )
    set_status(run.id, "done")
    return {
        "thread_id": thread_id,
        "run_id": run.id,
        "status": "done",
        "added": result.get("committed", 0),
    }


@router.post("/start")
def start(req: StartRequest) -> dict[str, Any]:
    return start_deepdive(req.topic_id)


@router.get("/proposals")
def proposals() -> list[dict]:
    with get_session() as s:
        tasks = s.exec(
            select(HitlTask)
            .where(HitlTask.kind == "deepdive_approval", HitlTask.status == "pending")
            .order_by(desc(HitlTask.created_at))
        ).all()
        out = []
        for t in tasks:
            run = s.get(Run, t.run_id)
            try:
                proposal = json.loads(t.prompt_json or "{}")
            except json.JSONDecodeError:
                proposal = {}
            out.append(
                {
                    "task_id": t.id,
                    "run_id": t.run_id,
                    "thread_id": run.thread_id if run else None,
                    "proposal": proposal,
                    "created_at": t.created_at.isoformat(),
                }
            )
        return out


@router.post("/resume")
def resume(req: ResumeRequest) -> dict[str, Any]:
    graph = build_deepdive_graph()
    result = graph.invoke(Command(resume=req.approve), config=_config(req.thread_id))
    set_status_by_thread(req.thread_id, "done")

    # Resolve the HITL task tied to this run.
    with get_session() as s:
        run = s.exec(select(Run).where(Run.thread_id == req.thread_id)).first()
        if run is not None:
            task = s.exec(
                select(HitlTask).where(
                    HitlTask.run_id == run.id, HitlTask.status == "pending"
                )
            ).first()
            if task is not None:
                task.status = "resolved"
                task.response_json = json.dumps({"approved": req.approve})
                task.resolved_at = utcnow()
                s.add(task)
                s.commit()

    return {
        "thread_id": req.thread_id,
        "approved": req.approve,
        "committed": result.get("committed", 0),
    }
