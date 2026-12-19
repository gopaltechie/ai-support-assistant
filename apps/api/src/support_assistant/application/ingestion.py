"""Document ingestion: parse, chunk, embed and store, idempotently by content hash."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import PurePath
from uuid import uuid4

from support_assistant.application.chunking import ChunkingConfig, chunk_document
from support_assistant.application.ports.clock import Clock
from support_assistant.application.ports.retrieval import ChunkStore, DocumentLoader, Embedder
from support_assistant.domain.documents import (
    Audience,
    DocumentRecord,
    DocumentStatus,
    EmbeddedChunk,
    IngestResult,
)
from support_assistant.domain.errors import DomainError, UnsupportedDocument, ValidationFailed
from support_assistant.observability.logging import get_logger

_log = get_logger(__name__)
EMBED_BATCH = 64


class LoaderRegistry:
    """Maps a file extension to the loader that can parse it."""

    def __init__(self, loaders: Iterable[DocumentLoader]) -> None:
        self._by_extension: dict[str, DocumentLoader] = {}
        for loader in loaders:
            for extension in loader.extensions:
                self._by_extension[extension.lower()] = loader

    @property
    def extensions(self) -> frozenset[str]:
        return frozenset(self._by_extension)

    def for_filename(self, filename: str) -> DocumentLoader:
        extension = PurePath(filename).suffix.lower()
        loader = self._by_extension.get(extension)
        if loader is None:
            supported = ", ".join(sorted(self._by_extension))
            raise UnsupportedDocument(
                f"Unsupported file type '{extension or filename}'. Supported: {supported}"
            )
        return loader


@dataclass(frozen=True, slots=True)
class IngestionSettings:
    max_bytes: int = 25 * 1024 * 1024
    chunking: ChunkingConfig = field(default_factory=ChunkingConfig)


class IngestDocument:
    def __init__(
        self,
        loaders: LoaderRegistry,
        embedder: Embedder,
        store: ChunkStore,
        clock: Clock,
        settings: IngestionSettings | None = None,
    ) -> None:
        self._loaders = loaders
        self._embedder = embedder
        self._store = store
        self._clock = clock
        self._settings = settings or IngestionSettings()

    @property
    def supported_extensions(self) -> frozenset[str]:
        return self._loaders.extensions

    def execute(
        self,
        filename: str,
        data: bytes,
        *,
        audience: Audience = Audience.PUBLIC,
        source_path: str | None = None,
    ) -> IngestResult:
        source = source_path or filename
        content_hash = hashlib.sha256(data).hexdigest()
        existing = self._store.get_document_by_source(source)
        if (
            existing
            and existing.status is DocumentStatus.ACTIVE
            and existing.content_hash == content_hash
            and existing.audience is audience
        ):
            return IngestResult(
                source, "unchanged", existing.chunk_count, existing.id, existing.version
            )

        try:
            return self._ingest(filename, data, source, content_hash, audience, existing)
        except DomainError as error:
            return self._fail(source, filename, content_hash, audience, existing, error.message)
        except Exception as error:  # a corrupt file must not abort a batch
            _log.warning("ingest_failed", source=source, error=type(error).__name__)
            return self._fail(
                source,
                filename,
                content_hash,
                audience,
                existing,
                f"Could not parse file: {type(error).__name__}",
            )

    def _ingest(
        self,
        filename: str,
        data: bytes,
        source: str,
        content_hash: str,
        audience: Audience,
        existing: DocumentRecord | None,
    ) -> IngestResult:
        if len(data) > self._settings.max_bytes:
            raise ValidationFailed(f"File exceeds the {self._settings.max_bytes // 2**20} MB limit")
        if not data:
            raise ValidationFailed("File is empty")
        parsed = self._loaders.for_filename(filename).load(data, filename)
        chunks = chunk_document(parsed, self._settings.chunking)
        if not chunks:
            raise ValidationFailed("No extractable text found in the file")

        embeddings = self._embed([c.embedding_text(parsed.title) for c in chunks])
        record = DocumentRecord(
            id=existing.id if existing else uuid4(),
            source_path=source,
            title=parsed.title,
            format=PurePath(filename).suffix.lower().lstrip("."),
            content_hash=content_hash,
            audience=audience,
            version=(existing.version + 1) if existing else 1,
            status=DocumentStatus.ACTIVE,
            chunk_count=len(chunks),
            ingested_at=self._clock.now(),
        )
        stored = self._store.replace_document(
            record, [EmbeddedChunk(c, e) for c, e in zip(chunks, embeddings, strict=True)]
        )
        return IngestResult(
            source,
            "ingested",
            len(chunks),
            stored.id,
            stored.version,
            warnings=list(parsed.warnings),
        )

    def _embed(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        vectors: list[tuple[float, ...]] = []
        for start in range(0, len(texts), EMBED_BATCH):
            vectors.extend(self._embedder.embed_documents(texts[start : start + EMBED_BATCH]))
        return vectors

    def _fail(
        self,
        source: str,
        filename: str,
        content_hash: str,
        audience: Audience,
        existing: DocumentRecord | None,
        message: str,
    ) -> IngestResult:
        if existing is None:
            self._store.record_failure(
                DocumentRecord(
                    id=uuid4(),
                    source_path=source,
                    title=PurePath(filename).stem,
                    format=PurePath(filename).suffix.lower().lstrip("."),
                    content_hash=content_hash,
                    audience=audience,
                    version=0,
                    status=DocumentStatus.FAILED,
                    chunk_count=0,
                    ingested_at=self._clock.now(),
                    error=message,
                )
            )
        return IngestResult(source, "failed", error=message)


AudienceResolver = Callable[[PurePath], Audience]


def audience_from_path(relative: PurePath) -> Audience:
    """Folder convention: `internal/` and `customer/` top-level folders; everything else public."""
    top = relative.parts[0].lower() if len(relative.parts) > 1 else ""
    if top == Audience.INTERNAL.value:
        return Audience.INTERNAL
    if top == Audience.CUSTOMER.value:
        return Audience.CUSTOMER
    return Audience.PUBLIC
