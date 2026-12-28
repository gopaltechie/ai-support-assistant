"""Tools exposed to the model.

No tool accepts a customer identifier. Account tools close over the verified identity in
the request context, so the model cannot address another customer (ADR 0004).
"""

from __future__ import annotations

import html
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from support_assistant.application.context import RequestContext
from support_assistant.application.ports.llm import ToolSpec
from support_assistant.application.retrieval import RetrievalService
from support_assistant.domain.documents import Citation, RetrievedChunk

NO_RELEVANT_DOCUMENTS = (
    "NO_RELEVANT_DOCUMENTS: nothing in the knowledge base answers this question. "
    "Tell the customer you could not find it and offer a human agent."
)
MAX_QUERY_CHARS = 500


@dataclass(frozen=True, slots=True)
class ToolOutcome:
    content: str
    ok: bool = True
    detail: dict[str, Any] = field(default_factory=dict)


class CitationLedger:
    """Numbers every document chunk shown to the model during one answer."""

    def __init__(self) -> None:
        self._chunks: list[RetrievedChunk] = []
        self.empty_searches = 0

    def add(self, chunk: RetrievedChunk) -> int:
        for index, existing in enumerate(self._chunks, start=1):
            if existing.chunk_id == chunk.chunk_id:
                return index
        self._chunks.append(chunk)
        return len(self._chunks)

    def __len__(self) -> int:
        return len(self._chunks)

    def texts(self) -> tuple[str, ...]:
        return tuple(chunk.text for chunk in self._chunks)

    def citation(self, index: int) -> Citation | None:
        if not 1 <= index <= len(self._chunks):
            return None
        chunk = self._chunks[index - 1]
        snippet = " ".join(chunk.text.split())[:220]
        return Citation(index, chunk.document_title, chunk.source_path, chunk.location, snippet)


class Tool(Protocol):
    spec: ToolSpec
    requires_verified: bool
    status_text: str

    def run(
        self, ctx: RequestContext, arguments: dict[str, Any], ledger: CitationLedger
    ) -> ToolOutcome: ...


def _escape(text: str) -> str:
    return text.replace("</document", "< /document")


class SearchDocsTool:
    requires_verified = False
    status_text = "Searching our documentation…"
    spec = ToolSpec(
        name="search_docs",
        description=(
            "Search the company knowledge base (policies, product guides, FAQs, pricing). "
            "Returns numbered documents to cite."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "What to look up, in plain words."}
            },
            "required": ["query"],
        },
    )

    def __init__(self, retrieval: RetrievalService) -> None:
        self._retrieval = retrieval

    def run(
        self, ctx: RequestContext, arguments: dict[str, Any], ledger: CitationLedger
    ) -> ToolOutcome:
        query = arguments.get("query")
        if not isinstance(query, str) or not query.strip():
            return ToolOutcome("Invalid arguments: 'query' must be a non-empty string.", ok=False)
        result = self._retrieval.search(query.strip()[:MAX_QUERY_CHARS], ctx.audiences)
        detail = {
            "query": query[:120],
            "considered": len(result.considered),
            "returned": len(result.chunks),
            "top_relevance": result.considered[0].relevance if result.considered else 0.0,
        }
        if not result.chunks:
            ledger.empty_searches += 1
            return ToolOutcome(NO_RELEVANT_DOCUMENTS, detail=detail)
        blocks = []
        for chunk in result.chunks:
            index = ledger.add(chunk)
            title = html.escape(chunk.document_title)
            location = html.escape(chunk.location)
            blocks.append(
                f'<document id="{index}" title="{title}" location="{location}">\n'
                f"{_escape(chunk.text)}\n</document>"
            )
        return ToolOutcome("<documents>\n" + "\n".join(blocks) + "\n</documents>", detail=detail)


class ToolRegistry:
    def __init__(self, tools: Sequence[Tool]) -> None:
        self._tools = {tool.spec.name: tool for tool in tools}

    def available(self, ctx: RequestContext) -> list[Tool]:
        return [t for t in self._tools.values() if ctx.is_verified or not t.requires_verified]

    def specs_for(self, ctx: RequestContext) -> tuple[ToolSpec, ...]:
        return tuple(t.spec for t in self.available(ctx))

    def get(self, ctx: RequestContext, name: str) -> Tool | None:
        return next((t for t in self.available(ctx) if t.spec.name == name), None)
