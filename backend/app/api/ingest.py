"""Durable, idempotent ingest endpoint (PLAN.md §4 / §5).

Persist-input-first: every event is written to `captures` before any
processing. `client_id` (the in-extension content hash) is unique, so
re-delivery of the same event is a no-op. We return the accepted client_ids
so the extension can clear exactly those from its outbox.

Phase 0 only persists raw captures. The durable ingest graph (extraction,
embeddings, cards) is added in Phase 1/2.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Literal, Optional

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlmodel import select

from app.db import get_session
from app.models import Capture

router = APIRouter(prefix="/ingest", tags=["ingest"])


class CaptureEvent(BaseModel):
    type: Literal["article", "search", "llm_chat"]
    url: str = ""
    title: str = ""
    client_id: Optional[str] = None
    captured_at: Optional[datetime] = None
    payload: dict[str, Any] = Field(default_factory=dict)


class IngestRequest(BaseModel):
    events: list[CaptureEvent]


class IngestResponse(BaseModel):
    accepted: list[str]
    duplicates: list[str]
    count: int


def _derive_client_id(ev: CaptureEvent) -> str:
    if ev.client_id:
        return ev.client_id
    basis = f"{ev.type}|{ev.url}|{ev.title}|{json.dumps(ev.payload, sort_keys=True)}"
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()


def _extract_text(ev: CaptureEvent) -> str:
    p = ev.payload
    if ev.type == "article":
        return str(p.get("text", ""))
    if ev.type == "search":
        clicked = ", ".join(p.get("clicked", []) or [])
        return f"query: {p.get('query', '')}\nclicked: {clicked}"
    if ev.type == "llm_chat":
        turns = p.get("turns", []) or []
        return "\n".join(f"{t.get('role', '?')}: {t.get('text', '')}" for t in turns)
    return ""


@router.post("", response_model=IngestResponse)
@router.post("/", response_model=IngestResponse)
def ingest(req: IngestRequest) -> IngestResponse:
    accepted: list[str] = []
    duplicates: list[str] = []

    from app.dblock import write_lock

    with write_lock, get_session() as s:
        for ev in req.events:
            cid = _derive_client_id(ev)
            existing = s.exec(
                select(Capture).where(Capture.client_id == cid)
            ).first()
            if existing is not None:
                duplicates.append(cid)
                continue

            text = _extract_text(ev)
            content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
            capture = Capture(
                type=ev.type,
                url=ev.url,
                title=ev.title,
                client_id=cid,
                content_hash=content_hash,
                raw_text=text,
                meta_json=json.dumps(ev.payload.get("meta", {})),
                captured_at=ev.captured_at or datetime.utcnow(),
            )
            s.add(capture)
            accepted.append(cid)
        s.commit()

    # Persist-input-first: captures are now durably stored. Heavy LLM processing
    # happens in the single background worker (serialized) so concurrent ingests
    # never contend for the SQLite write lock.
    if accepted:
        from app.worker import notify

        notify()

    return IngestResponse(
        accepted=accepted, duplicates=duplicates, count=len(accepted)
    )
