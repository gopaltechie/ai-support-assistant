"""In-memory ChunkStore: same contract as the Postgres adapter, no database needed."""

from __future__ import annotations

import math
import threading
from collections import Counter
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from uuid import UUID, uuid4

from support_assistant.domain.documents import (
    Audience,
    DocumentRecord,
    DocumentStatus,
    EmbeddedChunk,
    RetrievedChunk,
)
from support_assistant.domain.text import content_tokens


@dataclass(frozen=True, slots=True)
class _StoredChunk:
    id: UUID
    document_id: UUID
    embedded: EmbeddedChunk
    tokens: tuple[str, ...]


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


class InMemoryChunkStore:
    def __init__(self) -> None:
        self._documents: dict[str, DocumentRecord] = {}
        self._chunks: dict[UUID, list[_StoredChunk]] = {}
        self._lock = threading.RLock()

    # --- documents -------------------------------------------------------------------------
    def get_document_by_source(self, source_path: str) -> DocumentRecord | None:
        with self._lock:
            return self._documents.get(source_path)

    def list_documents(self) -> list[DocumentRecord]:
        with self._lock:
            return sorted(self._documents.values(), key=lambda d: d.source_path)

    def replace_document(
        self, record: DocumentRecord, chunks: Sequence[EmbeddedChunk]
    ) -> DocumentRecord:
        with self._lock:
            self._documents[record.source_path] = record
            self._chunks[record.id] = [
                _StoredChunk(
                    uuid4(),
                    record.id,
                    chunk,
                    tuple(content_tokens(" ".join((*chunk.chunk.heading_path, chunk.chunk.text)))),
                )
                for chunk in chunks
            ]
            return record

    def record_failure(self, record: DocumentRecord) -> None:
        with self._lock:
            if record.source_path not in self._documents:
                self._documents[record.source_path] = record

    def delete_document(self, document_id: UUID) -> bool:
        with self._lock:
            for source, record in list(self._documents.items()):
                if record.id == document_id:
                    del self._documents[source]
                    self._chunks.pop(document_id, None)
                    return True
            return False

    # --- search ----------------------------------------------------------------------------
    def _eligible(
        self, audiences: Collection[Audience]
    ) -> list[tuple[DocumentRecord, _StoredChunk]]:
        return [
            (record, stored)
            for record in self._documents.values()
            if record.status is DocumentStatus.ACTIVE and record.audience in audiences
            for stored in self._chunks.get(record.id, [])
        ]

    @staticmethod
    def _hit(
        record: DocumentRecord, stored: _StoredChunk, *, vector: float = 0.0, keyword: float = 0.0
    ) -> RetrievedChunk:
        chunk = stored.embedded.chunk
        return RetrievedChunk(
            chunk_id=stored.id,
            document_id=record.id,
            document_title=record.title,
            source_path=record.source_path,
            text=chunk.text,
            heading_path=chunk.heading_path,
            locator=chunk.locator,
            vector_score=vector,
            keyword_score=keyword,
        )

    def vector_search(
        self, embedding: Sequence[float], k: int, audiences: Collection[Audience]
    ) -> list[RetrievedChunk]:
        with self._lock:
            scored = [
                (_cosine(embedding, stored.embedded.embedding), record, stored)
                for record, stored in self._eligible(audiences)
            ]
        scored.sort(key=lambda item: item[0], reverse=True)
        return [self._hit(r, s, vector=max(0.0, score)) for score, r, s in scored[:k]]

    def keyword_search(
        self, query: str, k: int, audiences: Collection[Audience]
    ) -> list[RetrievedChunk]:
        terms = set(content_tokens(query))
        if not terms:
            return []
        with self._lock:
            eligible = self._eligible(audiences)
        n_docs = max(len(eligible), 1)
        doc_freq: Counter[str] = Counter()
        for _, stored in eligible:
            doc_freq.update(set(stored.tokens) & terms)
        scored: list[tuple[float, DocumentRecord, _StoredChunk]] = []
        for record, stored in eligible:
            counts = Counter(stored.tokens)
            score = sum(
                (1 + math.log(counts[t])) * math.log(1 + n_docs / doc_freq[t])
                for t in terms
                if counts[t]
            )
            if score > 0:
                scored.append((score, record, stored))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [self._hit(r, s, keyword=score) for score, r, s in scored[:k]]
