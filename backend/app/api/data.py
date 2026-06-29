"""Read endpoints for the dashboard: recent captures and durable runs."""

from __future__ import annotations

from fastapi import APIRouter
from sqlmodel import desc, select

import json

from fastapi import HTTPException

from app.db import get_session
from app.models import (
    Capture,
    Card,
    Document,
    HitlTask,
    KnowledgeItem,
    Run,
    StudyNote,
    Topic,
    TopicLink,
)

router = APIRouter(tags=["data"])


@router.get("/captures")
def list_captures(limit: int = 50) -> list[dict]:
    with get_session() as s:
        rows = s.exec(
            select(Capture).order_by(desc(Capture.captured_at)).limit(limit)
        ).all()
        return [
            {
                "id": c.id,
                "type": c.type,
                "url": c.url,
                "title": c.title,
                "captured_at": c.captured_at.isoformat(),
                "processed": c.processed_at is not None,
                "preview": c.raw_text[:160],
            }
            for c in rows
        ]


@router.get("/runs")
def list_runs(limit: int = 50) -> list[dict]:
    with get_session() as s:
        rows = s.exec(select(Run).order_by(desc(Run.created_at)).limit(limit)).all()
        return [
            {
                "id": r.id,
                "kind": r.kind,
                "status": r.status,
                "thread_id": r.thread_id,
                "error": r.error,
                "updated_at": r.updated_at.isoformat(),
            }
            for r in rows
        ]


@router.get("/search")
def search(q: str, limit: int = 20) -> dict:
    """Search your knowledge by meaning (sqlite-vec embeddings) with a text
    fallback. Returns matching concepts, each with its source document."""
    q = (q or "").strip()
    if not q:
        return {"query": q, "mode": "none", "results": []}

    from app import vectorstore
    from app.db import vec_available
    from app.llm import get_provider

    results: list[dict] = []
    mode = "text"

    with get_session() as s:
        doc_title = {}
        for d in s.exec(select(Document)).all():
            cap = s.get(Capture, d.capture_id)
            doc_title[d.id] = (cap.title if cap else "") or (cap.url if cap else "")

        # Try semantic search first.
        if vec_available():
            try:
                qvec = get_provider().embed([q])[0]
                hits = vectorstore.search(s, "vec_knowledge_items", qvec, k=limit)
                if hits:
                    mode = "semantic"
                    for rowid, dist in hits:
                        it = s.get(KnowledgeItem, rowid)
                        if it is None:
                            continue
                        results.append(
                            {
                                "id": it.id,
                                "concept": it.concept,
                                "explanation": it.explanation,
                                "source": doc_title.get(it.document_id, ""),
                                "score": round(1.0 - dist, 3),
                            }
                        )
            except Exception:  # noqa: BLE001
                results = []

        # Fallback / supplement with text matching.
        if not results:
            ql = q.lower()
            for it in s.exec(select(KnowledgeItem)).all():
                if ql in it.concept.lower() or ql in it.explanation.lower():
                    results.append(
                        {
                            "id": it.id,
                            "concept": it.concept,
                            "explanation": it.explanation,
                            "source": doc_title.get(it.document_id, ""),
                            "score": None,
                        }
                    )
                if len(results) >= limit:
                    break

    return {"query": q, "mode": mode, "results": results}


@router.get("/flashcards")
def flashcards(topic: str | None = None, limit: int = 80) -> list[dict]:
    """Flashcards for a topic (or all), most important first. Front = concept,
    back = explanation. No quiz/grading — just study material."""
    with get_session() as s:
        allowed: set[int] | None = None
        if topic:
            t = s.exec(select(Topic).where(Topic.slug == topic)).first()
            if t is None:
                return []
            ids = {c.id for c in s.exec(select(Card).where(Card.topic_id == t.id)).all()}
            doc_ids = {
                l.document_id
                for l in s.exec(select(TopicLink).where(TopicLink.topic_id == t.id)).all()
            }
            if doc_ids:
                item_ids = {
                    it.id
                    for it in s.exec(
                        select(KnowledgeItem).where(KnowledgeItem.document_id.in_(doc_ids))  # type: ignore[attr-defined]
                    ).all()
                }
                for c in s.exec(select(Card)).all():
                    if c.knowledge_item_id in item_ids:
                        ids.add(c.id)
            allowed = ids

        items = {it.id: it for it in s.exec(select(KnowledgeItem)).all()}
        topic_names = {t.id: t.name for t in s.exec(select(Topic)).all()}
        out = []
        for c in s.exec(select(Card)).all():
            if allowed is not None and c.id not in allowed:
                continue
            ki = items.get(c.knowledge_item_id)
            out.append(
                {
                    "id": c.id,
                    "front": ki.concept if ki else c.question,
                    "back": c.answer,
                    "topic": topic_names.get(c.topic_id),
                    "level": c.level,
                    "importance": ki.importance if ki else 0.5,
                }
            )
        out.sort(key=lambda x: -x["importance"])
        return out[:limit]


@router.get("/documents")
def list_documents(limit: int = 100) -> list[dict]:
    """Sources you've read, newest first, with topic + whether a study note exists."""
    with get_session() as s:
        docs = s.exec(select(Document).order_by(desc(Document.created_at)).limit(limit)).all()
        notes = {n.document_id for n in s.exec(select(StudyNote)).all()}
        links = s.exec(select(TopicLink)).all()
        topic_by_doc: dict[int, list[int]] = {}
        for l in links:
            topic_by_doc.setdefault(l.document_id, []).append(l.topic_id)
        out = []
        for d in docs:
            cap = s.get(Capture, d.capture_id)
            tnames = []
            for tid in topic_by_doc.get(d.id, []):
                t = s.get(Topic, tid)
                if t:
                    tnames.append(t.name)
            out.append(
                {
                    "id": d.id,
                    "title": (cap.title if cap else "") or (cap.url if cap else ""),
                    "url": cap.url if cap else "",
                    "type": cap.type if cap else "",
                    "summary": d.summary,
                    "difficulty": d.difficulty,
                    "topics": tnames,
                    "has_note": d.id in notes,
                    "created_at": d.created_at.isoformat(),
                }
            )
        return out


@router.get("/documents/{doc_id}")
def get_document(doc_id: int) -> dict:
    """Full study note for a source: detailed summary, key details, caveats,
    tradeoffs, plus the atomic concepts."""
    with get_session() as s:
        doc = s.get(Document, doc_id)
        if doc is None:
            raise HTTPException(404, "document not found")
        cap = s.get(Capture, doc.capture_id)
        note = s.exec(select(StudyNote).where(StudyNote.document_id == doc_id)).first()
        items = s.exec(
            select(KnowledgeItem).where(KnowledgeItem.document_id == doc_id)
        ).all()

        def jl(v):
            try:
                return json.loads(v or "[]")
            except json.JSONDecodeError:
                return []

        return {
            "id": doc.id,
            "title": (cap.title if cap else "") or (cap.url if cap else ""),
            "url": cap.url if cap else "",
            "difficulty": doc.difficulty,
            "summary": doc.summary,
            "note": None
            if note is None
            else {
                "detailed_summary": note.detailed_summary,
                "key_points": jl(note.key_points_json),
                "caveats": jl(note.caveats_json),
                "tradeoffs": jl(note.tradeoffs_json),
            },
            "concepts": [
                {"concept": it.concept, "explanation": it.explanation} for it in items
            ],
        }


@router.post("/notes/backfill")
def notes_backfill(limit: int = 50) -> dict:
    """Generate rich study notes for documents that don't have one yet."""
    from app.processing import backfill_study_notes

    return {"generated": backfill_study_notes(limit=limit)}


@router.post("/process")
def process_now(limit: int = 200) -> dict:
    """Distill any not-yet-processed captures into knowledge (idempotent)."""
    from app.graphs.ingest import process_pending

    n = process_pending(limit=limit)
    return {"processed": n}


@router.get("/stats")
def stats() -> dict:
    """Headline counts for the 'what you've learned' view."""
    with get_session() as s:
        captures = s.exec(select(Capture)).all()
        return {
            "captures": len(captures),
            "processed": sum(1 for c in captures if c.processed_at is not None),
            "filtered": sum(1 for c in captures if c.is_learning is False),
            "documents": len(s.exec(select(Document)).all()),
            "knowledge_items": len(s.exec(select(KnowledgeItem)).all()),
            "topics": len(s.exec(select(Topic)).all()),
            "cards": len(s.exec(select(Card)).all()),
        }


@router.post("/reclassify")
def reclassify() -> dict:
    """Re-run the relevance gate over existing captures and purge noise from the
    knowledge base. Runs on the single worker thread (no write contention);
    poll /stats to see it take effect."""
    from app.worker import request_purge

    request_purge()
    return {"status": "started"}


@router.get("/filtered")
def list_filtered(limit: int = 100) -> list[dict]:
    """Captures the relevance gate filtered out as noise (audit view)."""
    with get_session() as s:
        rows = s.exec(
            select(Capture)
            .where(Capture.is_learning == False)  # noqa: E712
            .order_by(desc(Capture.captured_at))
            .limit(limit)
        ).all()
        return [
            {
                "id": c.id,
                "type": c.type,
                "title": c.title or c.url,
                "category": c.category,
                "reason": c.filter_reason,
            }
            for c in rows
        ]


@router.get("/topics")
def list_topics() -> list[dict]:
    """Topics with how many documents/concepts you've learned under each."""
    with get_session() as s:
        topics = s.exec(select(Topic).order_by(Topic.name)).all()
        links = s.exec(select(TopicLink)).all()
        items = s.exec(select(KnowledgeItem)).all()
        items_by_doc: dict[int, int] = {}
        for it in items:
            items_by_doc[it.document_id] = items_by_doc.get(it.document_id, 0) + 1

        docs_by_topic: dict[int, set[int]] = {}
        for link in links:
            docs_by_topic.setdefault(link.topic_id, set()).add(link.document_id)

        out = []
        for t in topics:
            doc_ids = docs_by_topic.get(t.id, set())
            concept_count = sum(items_by_doc.get(d, 0) for d in doc_ids)
            out.append(
                {
                    "id": t.id,
                    "slug": t.slug,
                    "name": t.name,
                    "mastery": round(t.mastery, 2),
                    "documents": len(doc_ids),
                    "concepts": concept_count,
                }
            )
        out.sort(key=lambda x: x["concepts"], reverse=True)
        return out


@router.get("/knowledge")
def list_knowledge(topic: str | None = None, limit: int = 200) -> list[dict]:
    """Concepts you've learned, newest first, optionally filtered by topic slug."""
    with get_session() as s:
        doc_titles = {
            d.id: (cap.title or cap.url)
            for d in s.exec(select(Document)).all()
            for cap in [s.get(Capture, d.capture_id)]
            if cap is not None
        }

        allowed_docs: set[int] | None = None
        if topic:
            t = s.exec(select(Topic).where(Topic.slug == topic)).first()
            if t is None:
                return []
            allowed_docs = {
                link.document_id
                for link in s.exec(
                    select(TopicLink).where(TopicLink.topic_id == t.id)
                ).all()
            }

        items = s.exec(
            select(KnowledgeItem).order_by(desc(KnowledgeItem.id)).limit(limit)
        ).all()
        out = []
        for it in items:
            if allowed_docs is not None and it.document_id not in allowed_docs:
                continue
            out.append(
                {
                    "id": it.id,
                    "concept": it.concept,
                    "explanation": it.explanation,
                    "importance": it.importance,
                    "source": doc_titles.get(it.document_id, ""),
                }
            )
        return out


@router.get("/focus")
def focus(limit: int = 10) -> list[dict]:
    """Weak areas — lowest-mastery / most-overdue topics first."""
    from app import mastery

    with get_session() as s:
        return mastery.focus_list(s, limit=limit)


@router.get("/hitl")
def list_hitl(limit: int = 50) -> list[dict]:
    """Pending human-in-the-loop tasks (the dashboard 'inbox')."""
    with get_session() as s:
        rows = s.exec(
            select(HitlTask)
            .where(HitlTask.status == "pending")
            .order_by(desc(HitlTask.created_at))
            .limit(limit)
        ).all()
        return [
            {
                "id": t.id,
                "run_id": t.run_id,
                "kind": t.kind,
                "prompt_json": t.prompt_json,
                "created_at": t.created_at.isoformat(),
            }
            for t in rows
        ]
