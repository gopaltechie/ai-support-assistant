"""Document, chunk and retrieval value objects."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from uuid import UUID


class Audience(StrEnum):
    """Who may see a document's content in answers."""

    PUBLIC = "public"  # anyone, including anonymous visitors
    CUSTOMER = "customer"  # signed-in customers only
    INTERNAL = "internal"  # staff only; never used to answer customers


class DocumentStatus(StrEnum):
    ACTIVE = "active"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class Section:
    """A contiguous piece of a parsed document with its structural position."""

    text: str
    heading_path: tuple[str, ...] = ()
    locator: str | None = None  # e.g. "page 3", "slide 2", "sheet Devices, rows 1-40"


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    title: str
    sections: tuple[Section, ...]
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Chunk:
    ordinal: int
    text: str
    heading_path: tuple[str, ...] = ()
    locator: str | None = None

    def embedding_text(self, title: str) -> str:
        """Text sent to the embedder: the chunk with its document and heading context."""
        context = " > ".join((title, *self.heading_path))
        return f"{context}\n{self.text}"


@dataclass(frozen=True, slots=True)
class EmbeddedChunk:
    chunk: Chunk
    embedding: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class DocumentRecord:
    id: UUID
    source_path: str
    title: str
    format: str
    content_hash: str
    audience: Audience
    version: int
    status: DocumentStatus
    chunk_count: int
    ingested_at: datetime
    error: str | None = None


@dataclass(frozen=True, slots=True)
class RetrievedChunk:
    chunk_id: UUID
    document_id: UUID
    document_title: str
    source_path: str
    text: str
    heading_path: tuple[str, ...] = ()
    locator: str | None = None
    vector_score: float = 0.0  # cosine similarity, 0..1
    keyword_score: float = 0.0
    fused_score: float = 0.0  # reciprocal rank fusion
    relevance: float = 0.0  # reranker output, 0..1; compared against the abstain threshold

    @property
    def location(self) -> str:
        """Human-readable position, e.g. 'Returns > Eligibility, page 2'."""
        parts = [" > ".join(self.heading_path)] if self.heading_path else []
        if self.locator:
            parts.append(self.locator)
        return ", ".join(parts)


@dataclass(frozen=True, slots=True)
class Citation:
    """A source an answer relied on, shown to the customer."""

    index: int
    document_title: str
    source_path: str
    location: str
    snippet: str


@dataclass(slots=True)
class IngestResult:
    source_path: str
    status: str  # ingested | unchanged | failed
    chunks: int = 0
    document_id: UUID | None = None
    version: int | None = None
    error: str | None = None
    warnings: list[str] = field(default_factory=list)
