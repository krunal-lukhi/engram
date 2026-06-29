"""Local Ollama provider, backed by LangChain chat models.

We use LangChain (`ChatOllama` / `OllamaEmbeddings`) rather than a separate
model-abstraction layer because the system already runs on LangGraph — so the
model calls, structured outputs (`with_structured_output`), tool-calling, and
tracing all live in one ecosystem (PLAN.md §5.6).

Requires a running Ollama (`ollama serve`) with the configured chat and
embedding models pulled. `health()` degrades gracefully if it's unreachable.
"""

from __future__ import annotations

from typing import Any

import httpx

from app.config import get_settings


class OllamaProvider:
    name = "ollama"

    def __init__(self) -> None:
        s = get_settings()
        self.base_url = s.ollama_base_url.rstrip("/")
        self.chat_model = s.ollama_chat_model
        self.embed_model = s.ollama_embed_model
        self._chat = None
        self._embeddings = None

    def _chat_model(self):
        if self._chat is None:
            from langchain_ollama import ChatOllama

            self._chat = ChatOllama(model=self.chat_model, base_url=self.base_url)
        return self._chat

    def _embedder(self):
        if self._embeddings is None:
            from langchain_ollama import OllamaEmbeddings

            self._embeddings = OllamaEmbeddings(
                model=self.embed_model, base_url=self.base_url
            )
        return self._embeddings

    def complete(
        self,
        system: str,
        user: str,
        schema: dict[str, Any] | None = None,
    ) -> Any:
        from langchain_core.messages import HumanMessage, SystemMessage

        messages = [SystemMessage(content=system), HumanMessage(content=user)]
        llm = self._chat_model()

        if schema is not None:
            # LangChain handles JSON-schema-constrained output natively.
            structured = llm.with_structured_output(schema)
            return structured.invoke(messages)

        return llm.invoke(messages).content

    def embed(self, texts: list[str]) -> list[list[float]]:
        return self._embedder().embed_documents(texts)

    def health(self) -> dict[str, Any]:
        try:
            r = httpx.get(f"{self.base_url}/api/tags", timeout=2.0)
            r.raise_for_status()
            models = [m.get("name", "") for m in r.json().get("models", [])]
            return {
                "provider": self.name,
                "ready": True,
                "base_url": self.base_url,
                "models_available": models,
            }
        except Exception as exc:
            return {
                "provider": self.name,
                "ready": False,
                "base_url": self.base_url,
                "error": str(exc),
            }
