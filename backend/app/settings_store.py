"""Tiny key/value settings accessor over the `settings` table.

Used for runtime-configurable knobs like the learning profile that drives the
relevance gate. Falls back to defaults when unset.
"""

from __future__ import annotations

from sqlmodel import select

from app.db import get_session
from app.models import Setting

# What counts as "learning" for the relevance gate. Editable at runtime.
DEFAULT_LEARNING_PROFILE = (
    "Genuine learning material the user wants to remember and be quizzed on: "
    "technology, software engineering, programming, computer science, AI / LLMs, "
    "data, math, science, engineering, and substantive technical or conceptual "
    "explanations (articles, blog posts, docs, tutorials, technical Q&A, and "
    "technical LLM conversations).\n"
    "NOT learning material (noise to filter out): shopping and product pages, "
    "searches for local places/classes/services (e.g. dance classes, restaurants, "
    "directions), social media feeds and profiles, entertainment, news skimming, "
    "job/exam logistics, account/login/settings pages, email, and personal admin."
)

DEFAULTS = {
    "learning_profile": DEFAULT_LEARNING_PROFILE,
}


def get_setting(key: str, default: str | None = None) -> str:
    with get_session() as s:
        row = s.exec(select(Setting).where(Setting.key == key)).first()
        if row is not None:
            return row.value
    if default is not None:
        return default
    return DEFAULTS.get(key, "")


def set_setting(key: str, value: str) -> None:
    with get_session() as s:
        row = s.exec(select(Setting).where(Setting.key == key)).first()
        if row is None:
            row = Setting(key=key, value=value)
        else:
            row.value = value
        s.add(row)
        s.commit()


def learning_profile() -> str:
    return get_setting("learning_profile", DEFAULT_LEARNING_PROFILE)
