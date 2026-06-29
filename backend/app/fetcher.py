"""Server-side full-article fetching + extraction.

When you read a public article we don't settle for the text rendered in your
tab (which can be partial, lazy-loaded, or just the slice on screen). We fetch
the article from its URL and extract the *complete* main content + metadata
with trafilatura, then that full content is what gets distilled into the
knowledge base. Pages that can't be fetched (login/JS-walled) fall back to the
text the extension captured.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)


def fetch_article(url: str) -> Optional[dict[str, Any]]:
    """Return {text, title, author, date, sitename, description} or None."""
    if not url or not url.startswith(("http://", "https://")):
        return None
    try:
        import trafilatura

        downloaded = trafilatura.fetch_url(url)
        if not downloaded:
            return None
        data = trafilatura.bare_extraction(
            downloaded,
            include_comments=False,
            include_tables=True,
            with_metadata=True,
            favor_recall=True,
        )
        if data is None:
            return None
        # Normalize across trafilatura versions (dict vs Document object).
        if hasattr(data, "as_dict"):
            data = data.as_dict()
        if not isinstance(data, dict):
            return None

        text = (data.get("text") or "").strip()
        if not text:
            return None
        return {
            "text": text,
            "title": (data.get("title") or "").strip(),
            "author": (data.get("author") or "").strip(),
            "date": (data.get("date") or "").strip(),
            "sitename": (data.get("sitename") or data.get("hostname") or "").strip(),
            "description": (data.get("description") or "").strip(),
        }
    except Exception as exc:  # network/parse failure -> caller falls back
        logger.warning("fetch_article failed for %s: %s", url, exc)
        return None
