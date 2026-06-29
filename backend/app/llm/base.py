"""LLMProvider protocol — the single seam for swapping providers."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class LLMProvider(Protocol):
    name: str

    def complete(
        self,
        system: str,
        user: str,
        schema: dict[str, Any] | None = None,
    ) -> Any:
        """Return a string, or a dict if a JSON `schema` is requested."""
        ...

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Return one embedding vector per input text."""
        ...

    def health(self) -> dict[str, Any]:
        """Lightweight readiness info for /health."""
        ...
