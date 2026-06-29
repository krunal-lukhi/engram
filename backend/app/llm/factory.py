"""Select the active provider from config."""

from __future__ import annotations

from functools import lru_cache

from app.config import get_settings
from app.llm.base import LLMProvider


@lru_cache
def get_provider() -> LLMProvider:
    provider = get_settings().llm_provider.lower()
    if provider == "ollama":
        from app.llm.ollama import OllamaProvider

        return OllamaProvider()
    # default
    from app.llm.mock import MockProvider

    return MockProvider()
