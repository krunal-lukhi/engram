"""Deterministic, dependency-free provider for development and tests.

No API key, no network, no model server required. Produces stable fake
output so the full pipeline can run end-to-end offline.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any


class MockProvider:
    name = "mock"

    def complete(
        self,
        system: str,
        user: str,
        schema: dict[str, Any] | None = None,
    ) -> Any:
        if schema is not None:
            props = schema.get("properties", {}) if isinstance(schema, dict) else {}
            if "knowledge_items" in props:
                # Produce a realistic-looking extraction derived from the input,
                # so the "what you've learned" view is meaningful offline.
                return _mock_extraction(user)
            if "score" in props and "feedback" in props:
                # Grading: lightweight token-overlap score so quizzes work offline.
                return _mock_grade(user)
            # Otherwise return a minimal object shaped like the requested schema.
            return _fake_object(schema, user)
        # Echo-style summary so output is deterministic but content-derived.
        snippet = re.sub(r"\s+", " ", user).strip()[:160]
        return f"[mock summary] {snippet}"

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [_fake_embedding(t) for t in texts]

    def health(self) -> dict[str, Any]:
        return {"provider": self.name, "ready": True}


def _fake_embedding(text: str, dim: int = 768) -> list[float]:
    """Stable pseudo-embedding derived from the text hash (unit-ish scale)."""
    h = hashlib.sha256(text.encode("utf-8")).digest()
    # Expand the 32-byte digest deterministically to `dim` floats in [-1, 1].
    out: list[float] = []
    i = 0
    while len(out) < dim:
        chunk = hashlib.sha256(h + i.to_bytes(4, "big")).digest()
        for b in chunk:
            out.append((b / 127.5) - 1.0)
            if len(out) == dim:
                break
        i += 1
    return out


_STOP = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "is", "are",
    "how", "what", "why", "with", "your", "you", "it", "its", "this", "that",
    "title", "type", "content", "about", "into", "from", "by", "be", "as",
}


def _mock_extraction(user: str) -> dict[str, Any]:
    """Best-effort, deterministic extraction from the prompt text.

    The processing layer passes "TITLE: ...\\nTYPE: ...\\nCONTENT:\\n<text>".
    """
    title = ""
    m = re.search(r"TITLE:\s*(.*)", user)
    if m:
        title = m.group(1).strip()
    content = user.split("CONTENT:", 1)[-1].strip()

    sentences = [
        s.strip()
        for s in re.split(r"(?<=[.!?])\s+", content)
        if len(s.strip()) > 20
    ][:4]

    summary = " ".join(sentences[:2])[:300] or f"[mock] {content[:140]}"

    knowledge_items = []
    for s in sentences:
        words = s.split()
        concept = " ".join(words[:6]) + ("…" if len(words) > 6 else "")
        knowledge_items.append(
            {"concept": concept, "explanation": s, "importance": 0.6}
        )

    # Topic(s) from the title's significant words.
    title_words = [
        w for w in re.findall(r"[A-Za-z][A-Za-z0-9+]{2,}", title)
        if w.lower() not in _STOP
    ]
    topic = " ".join(title_words[:3]) if title_words else "general"

    return {
        "summary": summary,
        "difficulty": "intermediate",
        "topics": [topic],
        "knowledge_items": knowledge_items,
    }


def _mock_grade(user: str) -> dict[str, Any]:
    """Token-overlap grade between EXPECTED and LEARNER ANSWER in the prompt."""
    expected = ""
    learner = ""
    me = re.search(r"EXPECTED:\s*(.*)", user)
    ml = re.search(r"LEARNER ANSWER:\s*(.*)", user, re.DOTALL)
    if me:
        expected = me.group(1).strip()
    if ml:
        learner = ml.group(1).strip()

    def toks(s: str) -> set[str]:
        return {w for w in re.findall(r"[a-z0-9]+", s.lower()) if w not in _STOP}

    exp, lrn = toks(expected), toks(learner)
    if not exp or not lrn:
        score = 0.0
    else:
        score = round(len(exp & lrn) / len(exp), 2)
    fb = "Good overlap with the expected answer." if score >= 0.6 else (
        "Partially correct." if score >= 0.3 else "Misses the key points."
    )
    return {"score": score, "feedback": f"[mock] {fb}"}


def _fake_object(schema: dict[str, Any], user: str) -> dict[str, Any]:
    props = schema.get("properties", {}) if isinstance(schema, dict) else {}
    obj: dict[str, Any] = {}
    for key, spec in props.items():
        t = spec.get("type") if isinstance(spec, dict) else "string"
        if t == "array":
            obj[key] = []
        elif t in ("number", "integer"):
            obj[key] = 0
        elif t == "object":
            obj[key] = {}
        else:
            obj[key] = f"[mock {key}]"
    # Make it obvious this came from the mock, while echoing some input.
    obj.setdefault("_note", "mock provider output")
    obj.setdefault("_input_preview", json.dumps(user[:80]))
    return obj
