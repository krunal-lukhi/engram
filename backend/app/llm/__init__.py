"""Pluggable LLM provider layer.

All model + embedding calls go through `LLMProvider` so the rest of the
system (and LangGraph nodes) stay provider-agnostic. See PLAN.md §5.6.
"""

from app.llm.base import LLMProvider
from app.llm.factory import get_provider

__all__ = ["LLMProvider", "get_provider"]
