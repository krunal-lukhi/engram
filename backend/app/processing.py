"""Turn raw captures into knowledge: Document + KnowledgeItems + Topics + Cards.

This is the minimal core of the Phase 2 "Understand" pipeline, pulled forward
so the dashboard can show what you've learned. In later phases this becomes the
durable LangGraph ingest graph (embeddings, semantic dedup, topic merging).
"""

from __future__ import annotations

import json
import logging
import re
from types import SimpleNamespace

from sqlmodel import Session, select

from app import vectorstore
from app.db import get_session, vec_available
from app.dblock import write_lock
from app.fetcher import fetch_article
from app.llm import get_provider
from app.models import (
    Capture,
    Card,
    Document,
    KnowledgeItem,
    Review,
    StudyNote,
    Topic,
    TopicLink,
    utcnow,
)

logger = logging.getLogger(__name__)

EXTRACTION_SCHEMA = {
    "type": "object",
    # `required` matters for Ollama structured output (empty {} is otherwise valid).
    "required": ["summary", "topics", "knowledge_items"],
    "properties": {
        "summary": {"type": "string"},
        "difficulty": {"type": "string"},
        "topics": {"type": "array", "items": {"type": "string"}},
        "knowledge_items": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["concept", "explanation"],
                "properties": {
                    "concept": {"type": "string"},
                    "explanation": {"type": "string"},
                    "importance": {"type": "number"},
                },
            },
        },
    },
}

_SYSTEM = (
    "You are a learning assistant. Read the content the user just consumed and "
    "extract durable knowledge. Return a concise summary, a difficulty level "
    "(beginner|intermediate|advanced), 1-3 normalized topic tags, and a list "
    "of atomic knowledge items (concept + a one-sentence explanation + an "
    "importance score 0..1). Focus on what's worth remembering.\n"
    "\n"
    "TOPIC RULES (important):\n"
    "- Topics must describe the SUBJECT MATTER of the content (the field or "
    "concept being learned), inferred from the CONTENT itself.\n"
    "- NEVER use the name of the website, app, tool, brand, company, or source "
    "as a topic (e.g. 'Gemini', 'ChatGPT', 'Google', 'Wikipedia', 'eBay', "
    "'YouTube', 'Reddit'). Those are sources, not subjects.\n"
    "- NEVER use generic activity/process words as a topic (e.g. 'online "
    "assessment', 'preparation', 'tutorial', 'guide', 'interview', 'search', "
    "'article', 'conversation').\n"
    "- Prefer broad, reusable subject areas a textbook chapter would use "
    "(e.g. 'retrieval-augmented generation', 'database indexing', "
    "'transformers', 'dynamic programming', 'spaced repetition', 'SQL joins').\n"
    "- Example: a Gemini chat about preparing for an eBay coding test -> topics "
    "like 'data structures', 'algorithms', 'SQL' (NOT 'Gemini', 'eBay', "
    "'online assessment')."
)

STUDY_NOTE_SCHEMA = {
    "type": "object",
    "required": ["detailed_summary", "key_points", "caveats", "tradeoffs"],
    "properties": {
        "detailed_summary": {"type": "string"},
        "key_points": {"type": "array", "items": {"type": "string"}},
        "caveats": {"type": "array", "items": {"type": "string"}},
        "tradeoffs": {"type": "array", "items": {"type": "string"}},
    },
}

_STUDY_NOTE_SYSTEM = (
    "You are an expert technical note-taker. Write a thorough STUDY NOTE for the "
    "content so the learner can deeply understand and recall it later. Provide:\n"
    "- detailed_summary: several sentences covering the specifics (how it works, "
    "key mechanisms, concrete details), not a vague overview.\n"
    "- key_points: the most important specific facts/details worth remembering.\n"
    "- caveats: important gotchas, limitations, common misconceptions, edge cases.\n"
    "- tradeoffs: design tradeoffs, pros/cons, when to use vs. avoid.\n"
    "Be specific and technical; prefer concrete detail over generalities."
)


TOPICS_SCHEMA = {
    "type": "object",
    "required": ["topics"],
    "properties": {"topics": {"type": "array", "items": {"type": "string"}}},
}

_TOPICS_SYSTEM = (
    "Identify 1-3 SUBJECT-MATTER topics for this content, inferred from the "
    "content itself (what is being learned).\n"
    "- NEVER use the website/app/tool/brand/company/source name (e.g. 'Gemini', "
    "'ChatGPT', 'Google', 'Wikipedia', 'eBay', 'YouTube').\n"
    "- NEVER use generic activity words (e.g. 'online assessment', 'preparation', "
    "'tutorial', 'guide', 'interview', 'search', 'conversation').\n"
    "- Prefer broad reusable subject areas (e.g. 'data structures', 'algorithms', "
    "'SQL', 'transformers', 'retrieval-augmented generation')."
)


def _derive_topics(title: str, text: str) -> list[str]:
    """Topics-only LLM call (for re-clustering existing documents)."""
    if not text.strip():
        return []
    try:
        out = get_provider().complete(
            _TOPICS_SYSTEM, f"TITLE: {title}\nCONTENT:\n{text[:6000]}", TOPICS_SCHEMA
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("derive_topics failed: %s", exc)
        return []
    if not isinstance(out, dict):
        return []
    return [str(t).strip() for t in (out.get("topics") or []) if str(t).strip()][:3]


def _json_list(val) -> str:
    if isinstance(val, list):
        return json.dumps([str(x).strip() for x in val if str(x).strip()])
    return "[]"


def _study_note_payload(title: str, text: str) -> Optional[dict]:
    """Call the LLM for a study note. No DB session held (slow call)."""
    if not text.strip():
        return None
    provider = get_provider()
    user = f"TITLE: {title}\nCONTENT:\n{text[:8000]}"
    try:
        out = provider.complete(_STUDY_NOTE_SYSTEM, user, STUDY_NOTE_SCHEMA)
    except Exception as exc:  # noqa: BLE001
        logger.warning("study note generation failed: %s", exc)
        return None
    return out if isinstance(out, dict) else None


def _save_study_note(session: Session, doc_id: int, out: dict) -> None:
    existing = session.exec(
        select(StudyNote).where(StudyNote.document_id == doc_id)
    ).first()
    if existing is not None:
        return
    session.add(
        StudyNote(
            document_id=doc_id,
            detailed_summary=str(out.get("detailed_summary", ""))[:6000],
            key_points_json=_json_list(out.get("key_points")),
            caveats_json=_json_list(out.get("caveats")),
            tradeoffs_json=_json_list(out.get("tradeoffs")),
        )
    )
    session.commit()
    logger.info("study note created for doc %s", doc_id)


def generate_study_note(session: Session, doc: Document, title: str, text: str) -> None:
    """Create the rich study note for a document (used inline during processing)."""
    existing = session.exec(
        select(StudyNote).where(StudyNote.document_id == doc.id)
    ).first()
    if existing is not None:
        return
    # Release any read transaction opened by the SELECT above before the slow
    # LLM call, so we never hold a lock across it.
    session.commit()
    out = _study_note_payload(title, text)
    if out is not None:
        _save_study_note(session, doc.id, out)


def backfill_study_notes(limit: int = 50) -> int:
    """Generate study notes for documents without one. LLM calls run OUTSIDE any
    open transaction to avoid SQLite write-lock contention."""
    # 1) Collect work (short read session).
    todo: list[tuple[int, str, str]] = []
    with get_session() as session:
        have = {n.document_id for n in session.exec(select(StudyNote)).all()}
        for doc in session.exec(select(Document)).all():
            if doc.id in have:
                continue
            cap = session.get(Capture, doc.capture_id)
            text = (cap.raw_text if cap else "") or doc.summary
            title = (cap.title if cap else "") or ""
            if text.strip():
                todo.append((doc.id, title, text))

    # 2) Generate notes one at a time; write each in a short session.
    count = 0
    for doc_id, title, text in todo[:limit]:
        out = _study_note_payload(title, text)
        if out is None:
            continue
        with get_session() as session:
            _save_study_note(session, doc_id, out)
        count += 1
    return count


def _slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "general"


# Cosine-distance below which two topic names are treated as the same topic
# (e.g. "RAG" ~ "Retrieval-Augmented Generation"). Tuned for nomic-embed-text.
TOPIC_MERGE_DISTANCE = 0.25

# Cosine-distance below which two documents are treated as the SAME source —
# only true near-identical snapshots (e.g. repeated captures of one streaming
# LLM chat, whose 2000-char signature prefix is essentially identical). Kept
# tight so that genuinely different articles on the same topic still get
# processed (and contribute/refresh flashcards via item-level merge below).
DOC_DEDUP_DISTANCE = 0.05

# Cosine-distance below which two knowledge items are the same concept — reading
# more refreshes the existing flashcard instead of creating a duplicate.
ITEM_MERGE_DISTANCE = 0.13


def _content_signature(title: str, text: str) -> str:
    return f"{title}\n{text[:2000]}"


def _cosine_distance(a: list[float], b: list[float]) -> float:
    import math

    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 1.0
    return 1.0 - dot / (na * nb)


def _embed_one(text: str) -> list[float] | None:
    try:
        return get_provider().embed([text])[0]
    except Exception as exc:  # noqa: BLE001
        logger.warning("embed failed: %s", exc)
        return None


def enrich_capture(capture_id: int) -> None:
    """For article captures, fetch the full public article and use it instead
    of the partial text the extension scraped. The network fetch runs with NO
    session held; only the short write is locked."""
    with get_session() as s:
        cap = s.get(Capture, capture_id)
        if cap is None or cap.type != "article" or not cap.url:
            return
        meta = json.loads(cap.meta_json or "{}")
        if meta.get("fetched_full"):
            return
        url, cur_len, cur_title = cap.url, len(cap.raw_text), cap.title

    fetched = fetch_article(url)
    if not fetched:
        return
    full = fetched["text"]
    if len(full) <= cur_len:
        return

    with write_lock, get_session() as s:
        cap = s.get(Capture, capture_id)
        if cap is None:
            return
        meta = json.loads(cap.meta_json or "{}")
        cap.raw_text = full[:50000]
        if fetched.get("title") and not cur_title:
            cap.title = fetched["title"]
        for k in ("author", "date", "sitename", "description"):
            if fetched.get(k):
                meta[k] = fetched[k]
        meta["fetched_full"] = True
        meta["full_chars"] = len(full)
        cap.meta_json = json.dumps(meta)
        s.add(cap)
        s.commit()
    logger.info("enriched capture %s with full article (%d chars)", capture_id, len(full))


CLASSIFY_SCHEMA = {
    "type": "object",
    "required": ["is_learning", "category", "reason"],
    "properties": {
        "is_learning": {"type": "boolean"},
        "category": {"type": "string"},
        "reason": {"type": "string"},
    },
}

# Brand/site DNS labels we can confidently filter without an LLM call. Matched
# against actual hostname labels (NOT substrings), so e.g. "ex.com" is not
# mistaken for "x.com" and "scholar..." is not mistaken for "ola".
_NOISE_HOST_LABELS = {
    "instagram", "facebook", "fb", "x", "twitter", "tiktok",
    "amazon", "ebay", "flipkart", "myntra", "aliexpress",
    "booking", "makemytrip", "goibibo", "zomato", "swiggy",
    "uber", "ola", "netflix", "spotify",
}
_NOISE_HOST_SUFFIXES = ("maps.google.com",)


def _is_noise_domain(url: str) -> bool:
    from urllib.parse import urlparse

    host = (urlparse(url).hostname or "").lower()
    if not host:
        return False
    if host.endswith(_NOISE_HOST_SUFFIXES):
        return True
    return bool(set(host.split(".")) & _NOISE_HOST_LABELS)

_CLASSIFY_SYSTEM = (
    "You are a strict relevance filter for a personal learning knowledge base. "
    "Given the user's learning profile and a captured page/search/chat, decide "
    "whether it is GENUINE learning material worth remembering and being quizzed "
    "on. Set is_learning=true ONLY for substantive learning content that matches "
    "the profile; set false for noise (shopping, local places/classes/services, "
    "social media, entertainment, logistics, account pages, navigation). Give a "
    "short category and a one-line reason."
)


def classify_capture(capture) -> dict:
    """The relevance gate: is this capture genuine learning material?

    Takes any object exposing .url/.title/.raw_text/.type/.id. Holds NO DB
    session (the LLM call is slow), so callers must snapshot fields first.
    """
    from app.settings_store import learning_profile

    if _is_noise_domain(capture.url or ""):
        return {
            "is_learning": False,
            "category": "non-learning-site",
            "reason": "source is a shopping/social/logistics site",
        }

    text = (capture.raw_text or "")[:3000]
    user = (
        f"USER LEARNING PROFILE:\n{learning_profile()}\n\n"
        f"CAPTURE TYPE: {capture.type}\n"
        f"TITLE: {capture.title}\n"
        f"URL: {capture.url}\n"
        f"CONTENT (excerpt):\n{text}\n\n"
        "Is this genuine learning material to remember and be quizzed on?"
    )
    try:
        out = get_provider().complete(_CLASSIFY_SYSTEM, user, CLASSIFY_SCHEMA)
    except Exception as exc:  # noqa: BLE001
        # On classifier failure, keep it (don't risk losing real learning).
        logger.warning("classify failed for capture %s: %s", capture.id, exc)
        return {"is_learning": True, "category": "unknown", "reason": "classifier unavailable; kept"}
    if not isinstance(out, dict):
        return {"is_learning": True, "category": "unknown", "reason": "bad classifier output; kept"}
    return {
        "is_learning": bool(out.get("is_learning")),
        "category": str(out.get("category", ""))[:40],
        "reason": str(out.get("reason", ""))[:200],
    }


def mark_filtered(capture_id: int, category: str, reason: str) -> None:
    """Record a capture as noise: kept for audit, but no knowledge derived."""
    with write_lock, get_session() as s:
        cap = s.get(Capture, capture_id)
        if cap is None:
            return
        cap.is_learning = False
        cap.category = category
        cap.filter_reason = reason
        cap.processed_at = utcnow()
        s.add(cap)
        s.commit()
    logger.info("filtered noise capture %s (%s): %s", capture_id, category, reason)


def _resolve_topic_with_vec(session: Session, name: str, vec: list[float] | None) -> Topic:
    """Topic resolution using a precomputed embedding (no LLM call here)."""
    slug = _slugify(name)
    existing = session.exec(select(Topic).where(Topic.slug == slug)).first()
    if existing is not None:
        return existing
    if vec is not None:
        hits = vectorstore.search(session, "vec_topics", vec, k=1)
        if hits and hits[0][1] < TOPIC_MERGE_DISTANCE:
            merged = session.get(Topic, hits[0][0])
            if merged is not None:
                return merged
    topic = Topic(slug=slug, name=name.strip() or "General")
    session.add(topic)
    session.commit()
    session.refresh(topic)
    if vec is not None:
        vectorstore.upsert(session, "vec_topics", topic.id, vec)
    return topic


def extract_and_store(capture_id: int) -> int | None:
    """Turn a learning capture into Document + knowledge items + cards + note.

    All LLM/embedding work happens with NO DB session open; the final
    persistence is a single short transaction under the global write lock, so
    we never hold a SQLite write lock across a slow model call.
    """
    # 1) Load fields (short read).
    with get_session() as s:
        cap = s.get(Capture, capture_id)
        if cap is None:
            return None
        title, text, ctype = cap.title, cap.raw_text, cap.type

    if not text.strip():
        with write_lock, get_session() as s:
            cap = s.get(Capture, capture_id)
            if cap is not None:
                cap.processed_at = utcnow()
                s.add(cap)
                s.commit()
        return None

    use_vec = vec_available()

    # 1b) Semantic dedup: if this content is a near-duplicate of an existing
    # document (e.g. a repeated streaming snapshot of the same chat), skip it
    # instead of creating another card-generating document.
    sig_vec = _embed_one(_content_signature(title, text)) if use_vec else None
    if sig_vec is not None:
        with get_session() as s:
            hits = vectorstore.search(s, "vec_documents", sig_vec, k=1)
        if hits and hits[0][1] < DOC_DEDUP_DISTANCE:
            with write_lock, get_session() as s:
                cap = s.get(Capture, capture_id)
                if cap is not None:
                    cap.processed_at = utcnow()
                    cap.category = "duplicate"
                    cap.filter_reason = f"near-duplicate of document {hits[0][0]} (dist={hits[0][1]:.3f})"
                    s.add(cap)
                    s.commit()
            logger.info(
                "dedup: capture %s ~ document %s (dist=%.3f), skipped",
                capture_id, hits[0][0], hits[0][1],
            )
            return None

    # 2) LLM extraction (no session held).
    provider = get_provider()
    user = f"TITLE: {title}\nTYPE: {ctype}\nCONTENT:\n{text[:8000]}"
    try:
        result = provider.complete(_SYSTEM, user, EXTRACTION_SCHEMA)
    except Exception as exc:  # provider/network failure -> leave for retry
        logger.warning("extraction failed for capture %s: %s", capture_id, exc)
        return None
    if not isinstance(result, dict):
        result = {}

    summary = str(result.get("summary", ""))[:2000]
    difficulty = str(result.get("difficulty", ""))
    topic_names = [str(t).strip() for t in (result.get("topics") or []) if str(t).strip()]

    # 3) Precompute all embeddings + study note (no session held).
    # vec_documents stores the content-signature embedding (computed above) so
    # future dedup lookups compare like-for-like.
    doc_vec = sig_vec
    topic_vecs = {n: (_embed_one(n) if use_vec else None) for n in topic_names}
    items: list[tuple[str, str, float, list[float] | None]] = []
    for it in result.get("knowledge_items") or []:
        if not isinstance(it, dict):
            continue
        concept = str(it.get("concept", "")).strip()
        explanation = str(it.get("explanation", "")).strip()
        if not concept and not explanation:
            continue
        concept = concept or explanation[:60]
        ivec = _embed_one(f"{concept}: {explanation}") if use_vec else None
        items.append((concept, explanation, float(it.get("importance", 0.5) or 0.5), ivec))
    note = _study_note_payload(title, text)

    # 4) Persist everything in one short, LLM-free, serialized transaction.
    with write_lock:
        with get_session() as s:
            cap = s.get(Capture, capture_id)
            if cap is None:
                return None
            doc = Document(capture_id=capture_id, summary=summary, difficulty=difficulty)
            s.add(doc)
            s.commit()
            s.refresh(doc)
            doc_id = doc.id
            if doc_vec is not None:
                vectorstore.upsert(s, "vec_documents", doc_id, doc_vec)

            topic_objs = [_resolve_topic_with_vec(s, n, topic_vecs.get(n)) for n in topic_names]
            for t in topic_objs:
                s.add(TopicLink(document_id=doc_id, topic_id=t.id))
            s.commit()
            primary = topic_objs[0].id if topic_objs else None

            for concept, explanation, importance, ivec in items:
                # If we've already learned this concept, refresh its flashcard
                # instead of creating a duplicate (merge purely by meaning).
                merged_into = None
                if ivec is not None:
                    hits = vectorstore.search(s, "vec_knowledge_items", ivec, k=1)
                    if hits and hits[0][1] < ITEM_MERGE_DISTANCE:
                        merged_into = hits[0][0]

                if merged_into is not None:
                    ki = s.get(KnowledgeItem, merged_into)
                    if ki is not None:
                        ki.explanation = explanation  # refresh with newest reading
                        ki.importance = max(ki.importance, importance)
                        s.add(ki)
                        for c in s.exec(select(Card).where(Card.knowledge_item_id == ki.id)).all():
                            c.answer = explanation
                            s.add(c)
                        s.commit()
                        if ivec is not None:
                            vectorstore.upsert(s, "vec_knowledge_items", ki.id, ivec)
                        logger.info("flashcard refreshed: concept '%s' (item %s)", concept, ki.id)
                        continue

                ki = KnowledgeItem(
                    document_id=doc_id, concept=concept, explanation=explanation, importance=importance
                )
                s.add(ki)
                s.commit()
                s.refresh(ki)
                if ivec is not None:
                    vectorstore.upsert(s, "vec_knowledge_items", ki.id, ivec)
                s.add(
                    Card(
                        knowledge_item_id=ki.id, topic_id=primary,
                        question=f"What is: {concept}?", answer=explanation, type="recall",
                    )
                )
            if note is not None:
                _save_study_note(s, doc_id, note)

            cap.processed_at = utcnow()
            s.add(cap)
            s.commit()
    logger.info("processed capture %s -> document %s", capture_id, doc_id)
    return doc_id


def _delete_document_knowledge(session: Session, doc_id: int) -> None:
    """Remove a document and everything derived from it (for noise cleanup).

    Uses raw SQL on the session's connection in strict child-first order so FK
    constraints are satisfied (mixing ORM deletes with raw vec SQL led to
    ambiguous flush ordering and FK failures)."""
    conn = session.connection()
    item_ids = [
        r[0]
        for r in conn.exec_driver_sql(
            "SELECT id FROM knowledge_items WHERE document_id = ?", (doc_id,)
        ).fetchall()
    ]
    for iid in item_ids:
        card_ids = [
            r[0]
            for r in conn.exec_driver_sql(
                "SELECT id FROM cards WHERE knowledge_item_id = ?", (iid,)
            ).fetchall()
        ]
        for cid in card_ids:
            conn.exec_driver_sql("DELETE FROM reviews WHERE card_id = ?", (cid,))
            conn.exec_driver_sql("DELETE FROM cards WHERE id = ?", (cid,))
        if vec_available():
            conn.exec_driver_sql("DELETE FROM vec_knowledge_items WHERE rowid = ?", (iid,))
        conn.exec_driver_sql("DELETE FROM knowledge_items WHERE id = ?", (iid,))
    conn.exec_driver_sql("DELETE FROM topic_links WHERE document_id = ?", (doc_id,))
    conn.exec_driver_sql("DELETE FROM study_notes WHERE document_id = ?", (doc_id,))
    if vec_available():
        conn.exec_driver_sql("DELETE FROM vec_documents WHERE rowid = ?", (doc_id,))
    conn.exec_driver_sql("DELETE FROM documents WHERE id = ?", (doc_id,))
    session.commit()


def _prune_orphan_topics() -> int:
    """Drop topics that no longer have any documents or cards."""
    removed = 0
    with write_lock, get_session() as s:
        for t in s.exec(select(Topic)).all():
            has_link = s.exec(
                select(TopicLink).where(TopicLink.topic_id == t.id)
            ).first()
            has_card = s.exec(select(Card).where(Card.topic_id == t.id)).first()
            if has_link is None and has_card is None:
                vectorstore.delete(s, "vec_topics", t.id)
                s.delete(t)
                removed += 1
        s.commit()
    return removed


def purge_noise(limit: int = 1000) -> dict:
    """Re-run the relevance gate over already-kept captures and remove the
    knowledge derived from anything now judged to be noise. For cleaning up a
    knowledge base that was built before the relevance gate existed."""
    with get_session() as s:
        cap_ids = [
            c.id
            for c in s.exec(
                select(Capture).where(
                    Capture.processed_at != None,  # noqa: E711
                    (Capture.is_learning == True) | (Capture.is_learning == None),  # noqa: E711,E712
                ).limit(limit)
            ).all()
        ]

    removed = 0
    kept = 0
    for cid in cap_ids:
        # Snapshot fields, then classify WITHOUT holding a session (slow LLM call).
        with get_session() as s:
            cap = s.get(Capture, cid)
            if cap is None:
                continue
            snap = SimpleNamespace(
                id=cap.id, url=cap.url, title=cap.title,
                raw_text=cap.raw_text, type=cap.type,
            )
        res = classify_capture(snap)
        if res["is_learning"]:
            with write_lock, get_session() as s:
                cap = s.get(Capture, cid)
                if cap is not None:
                    cap.is_learning = True
                    cap.category = res["category"]
                    cap.filter_reason = res["reason"]
                    s.add(cap)
                    s.commit()
            kept += 1
            continue
        with write_lock, get_session() as s:
            for d in s.exec(select(Document).where(Document.capture_id == cid)).all():
                _delete_document_knowledge(s, d.id)
        mark_filtered(cid, res["category"], res["reason"])
        removed += 1

    pruned = _prune_orphan_topics()
    logger.info("purge_noise: removed=%d kept=%d topics_pruned=%d", removed, kept, pruned)
    return {"removed": removed, "kept": kept, "topics_pruned": pruned}


def dedupe_existing() -> dict:
    """Find and remove near-duplicate documents (e.g. repeated streaming
    snapshots of the same chat). Keeps the earliest of each cluster."""
    with get_session() as s:
        docs = s.exec(select(Document)).all()
        info = []
        for d in docs:
            cap = s.get(Capture, d.capture_id)
            title = (cap.title if cap else "") or ""
            text = (cap.raw_text if cap else "") or d.summary
            info.append((d.id, d.created_at, title, text))

    # Embed each doc's content signature (LLM; no session held).
    vecs: dict[int, list[float]] = {}
    for doc_id, _created, title, text in info:
        v = _embed_one(_content_signature(title, text))
        if v is not None:
            vecs[doc_id] = v

    # Keep earliest per cluster (greedy).
    info.sort(key=lambda x: x[1] or 0)
    kept: list[tuple[int, list[float]]] = []
    removed = 0
    for doc_id, _created, _title, _text in info:
        v = vecs.get(doc_id)
        if v is None:
            kept.append((doc_id, []))
            continue
        dup_of = next(
            (kid for kid, kv in kept if kv and _cosine_distance(v, kv) < DOC_DEDUP_DISTANCE),
            None,
        )
        if dup_of is not None:
            with write_lock, get_session() as s:
                _delete_document_knowledge(s, doc_id)
            removed += 1
            logger.info("dedupe: document %s merged into %s", doc_id, dup_of)
        else:
            kept.append((doc_id, v))
            # Refresh the kept doc's signature embedding so future snapshots dedup.
            with write_lock, get_session() as s:
                vectorstore.upsert(s, "vec_documents", doc_id, v)
                s.commit()

    pruned = _prune_orphan_topics()
    logger.info("dedupe_existing: removed=%d topics_pruned=%d", removed, pruned)
    return {"removed": removed, "topics_pruned": pruned}


def recluster_existing() -> dict:
    """Re-derive subject-matter topics for existing documents from their content
    and re-link them (fixing vague source/tool-based topics). Orphaned topics
    are pruned afterward."""
    with get_session() as s:
        info = []
        for d in s.exec(select(Document)).all():
            cap = s.get(Capture, d.capture_id)
            title = (cap.title if cap else "") or ""
            text = (cap.raw_text if cap else "") or d.summary
            info.append((d.id, title, text))

    changed = 0
    for doc_id, title, text in info:
        topic_names = _derive_topics(title, text)  # LLM, no session held
        if not topic_names:
            continue
        topic_vecs = (
            {n: _embed_one(n) for n in topic_names} if vec_available() else {}
        )
        with write_lock, get_session() as s:
            s.connection().exec_driver_sql(
                "DELETE FROM topic_links WHERE document_id = ?", (doc_id,)
            )
            topic_objs = [_resolve_topic_with_vec(s, n, topic_vecs.get(n)) for n in topic_names]
            for t in topic_objs:
                s.add(TopicLink(document_id=doc_id, topic_id=t.id))
            primary = topic_objs[0].id if topic_objs else None
            # Re-point this document's cards to the new primary topic.
            item_ids = [
                r[0]
                for r in s.connection().exec_driver_sql(
                    "SELECT id FROM knowledge_items WHERE document_id = ?", (doc_id,)
                ).fetchall()
            ]
            for iid in item_ids:
                for c in s.exec(select(Card).where(Card.knowledge_item_id == iid)).all():
                    c.topic_id = primary
                    s.add(c)
            s.commit()
        changed += 1

    pruned = _prune_orphan_topics()
    logger.info("recluster_existing: reclustered=%d topics_pruned=%d", changed, pruned)
    return {"reclustered": changed, "topics_pruned": pruned}
