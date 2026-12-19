"""Ports for embeddings, chunk storage, reranking and document loading."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import Protocol
from uuid import UUID

from support_assistant.domain.documents import (
    Audience,
    DocumentRecord,
    EmbeddedChunk,
    ParsedDocument,
    RetrievedChunk,
)


class Embedder(Protocol):
    @property
    def dim(self) -> int: ...

    def embed_documents(self, texts: Sequence[str]) -> list[tuple[float, ...]]: ...

    def embed_query(self, text: str) -> tuple[float, ...]: ...


class ChunkStore(Protocol):
    """Persistence and search over documents and their embedded chunks."""

    def get_document_by_source(self, source_path: str) -> DocumentRecord | None: ...

    def list_documents(self) -> list[DocumentRecord]: ...

    def replace_document(
        self, record: DocumentRecord, chunks: Sequence[EmbeddedChunk]
    ) -> DocumentRecord:
        """Atomically upsert the document (by source path) and replace all its chunks."""
        ...

    def record_failure(self, record: DocumentRecord) -> None:
        """Persist a failed ingest only when no earlier version of the document exists."""
        ...

    def delete_document(self, document_id: UUID) -> bool: ...

    def vector_search(
        self, embedding: Sequence[float], k: int, audiences: Collection[Audience]
    ) -> list[RetrievedChunk]: ...

    def keyword_search(
        self, query: str, k: int, audiences: Collection[Audience]
    ) -> list[RetrievedChunk]: ...


class Reranker(Protocol):
    def rerank(self, query: str, candidates: Sequence[RetrievedChunk]) -> list[RetrievedChunk]:
        """Return candidates with `relevance` set, best first."""
        ...


class DocumentLoader(Protocol):
    extensions: frozenset[str]

    def load(self, data: bytes, filename: str) -> ParsedDocument: ...
