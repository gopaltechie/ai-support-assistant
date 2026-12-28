"""ChunkStore on Postgres: pgvector cosine search + full-text search (ADR 0002)."""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, text

from support_assistant.domain.documents import (
    Audience,
    DocumentRecord,
    DocumentStatus,
    EmbeddedChunk,
    RetrievedChunk,
)
from support_assistant.domain.text import STOPWORDS, words

_DOC_COLUMNS = (
    "id, source_path, title, format, content_hash, audience, version, status, "
    "chunk_count, ingested_at, error"
)
_HIT_COLUMNS = (
    "c.id AS chunk_id, c.document_id, d.title, d.source_path, c.text, c.heading_path, c.locator"
)
_SAFE_WORD = re.compile(r"^[a-z0-9]+$")


def _vector_literal(values: Sequence[float]) -> str:
    return "[" + ",".join(f"{v:.7g}" for v in values) + "]"


def _record(row: Any) -> DocumentRecord:
    return DocumentRecord(
        id=row.id,
        source_path=row.source_path,
        title=row.title,
        format=row.format,
        content_hash=row.content_hash,
        audience=Audience(row.audience),
        version=row.version,
        status=DocumentStatus(row.status),
        chunk_count=row.chunk_count,
        ingested_at=row.ingested_at,
        error=row.error,
    )


def _hit(row: Any, *, vector: float = 0.0, keyword: float = 0.0) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=row.chunk_id,
        document_id=row.document_id,
        document_title=row.title,
        source_path=row.source_path,
        text=row.text,
        heading_path=tuple(row.heading_path or ()),
        locator=row.locator,
        vector_score=max(0.0, vector),
        keyword_score=keyword,
    )


class PgVectorChunkStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get_document_by_source(self, source_path: str) -> DocumentRecord | None:
        with self._engine.connect() as connection:
            row = connection.execute(
                text(f"SELECT {_DOC_COLUMNS} FROM documents WHERE source_path = :source"),
                {"source": source_path},
            ).first()
        return _record(row) if row else None

    def list_documents(self) -> list[DocumentRecord]:
        with self._engine.connect() as connection:
            rows = connection.execute(
                text(f"SELECT {_DOC_COLUMNS} FROM documents ORDER BY source_path")
            ).all()
        return [_record(r) for r in rows]

    def replace_document(
        self, record: DocumentRecord, chunks: Sequence[EmbeddedChunk]
    ) -> DocumentRecord:
        with self._engine.begin() as connection:
            document_id = connection.execute(
                text(
                    """
                    INSERT INTO documents (id, source_path, title, format, content_hash, audience,
                                           version, status, chunk_count, error, ingested_at)
                    VALUES (:id, :source_path, :title, :format, :content_hash, :audience,
                            :version, :status, :chunk_count, :error, :ingested_at)
                    ON CONFLICT (source_path) DO UPDATE SET
                        title = EXCLUDED.title, format = EXCLUDED.format,
                        content_hash = EXCLUDED.content_hash, audience = EXCLUDED.audience,
                        version = EXCLUDED.version, status = EXCLUDED.status,
                        chunk_count = EXCLUDED.chunk_count, error = EXCLUDED.error,
                        ingested_at = EXCLUDED.ingested_at
                    RETURNING id
                    """
                ),
                {
                    "id": record.id,
                    "source_path": record.source_path,
                    "title": record.title,
                    "format": record.format,
                    "content_hash": record.content_hash,
                    "audience": record.audience.value,
                    "version": record.version,
                    "status": record.status.value,
                    "chunk_count": record.chunk_count,
                    "error": record.error,
                    "ingested_at": record.ingested_at,
                },
            ).scalar_one()
            connection.execute(
                text("DELETE FROM chunks WHERE document_id = :id"), {"id": document_id}
            )
            if chunks:
                connection.execute(
                    text(
                        """
                        INSERT INTO chunks (
                            document_id, ordinal, text, heading_path, heading_text,
                            locator, embedding
                        ) VALUES (
                            :document_id, :ordinal, :text, :heading_path, :heading_text,
                            :locator, CAST(:embedding AS vector)
                        )
                        """
                    ),
                    [
                        {
                            "document_id": document_id,
                            "ordinal": item.chunk.ordinal,
                            "text": item.chunk.text,
                            "heading_path": list(item.chunk.heading_path),
                            "heading_text": " ".join(item.chunk.heading_path),
                            "locator": item.chunk.locator,
                            "embedding": _vector_literal(item.embedding),
                        }
                        for item in chunks
                    ],
                )
        return record if document_id == record.id else _with_id(record, document_id)

    def record_failure(self, record: DocumentRecord) -> None:
        with self._engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO documents (id, source_path, title, format, content_hash, audience,
                                           version, status, chunk_count, error, ingested_at)
                    VALUES (:id, :source_path, :title, :format, :content_hash, :audience,
                            0, 'failed', 0, :error, :ingested_at)
                    ON CONFLICT (source_path) DO NOTHING
                    """
                ),
                {
                    "id": record.id,
                    "source_path": record.source_path,
                    "title": record.title,
                    "format": record.format,
                    "content_hash": record.content_hash,
                    "audience": record.audience.value,
                    "error": record.error,
                    "ingested_at": record.ingested_at,
                },
            )

    def delete_document(self, document_id: UUID) -> bool:
        with self._engine.begin() as connection:
            result = connection.execute(
                text("DELETE FROM documents WHERE id = :id"), {"id": document_id}
            )
        return result.rowcount > 0

    def vector_search(
        self, embedding: Sequence[float], k: int, audiences: Collection[Audience]
    ) -> list[RetrievedChunk]:
        with self._engine.connect() as connection:
            rows = connection.execute(
                text(
                    f"""
                    SELECT {_HIT_COLUMNS},
                           1 - (c.embedding <=> CAST(:query AS vector)) AS score
                    FROM chunks c JOIN documents d ON d.id = c.document_id
                    WHERE d.status = 'active' AND d.audience = ANY(CAST(:audiences AS text[]))
                    ORDER BY c.embedding <=> CAST(:query AS vector)
                    LIMIT :k
                    """
                ),
                {
                    "query": _vector_literal(embedding),
                    "audiences": [a.value for a in audiences],
                    "k": k,
                },
            ).all()
        return [_hit(r, vector=float(r.score)) for r in rows]

    def keyword_search(
        self, query: str, k: int, audiences: Collection[Audience]
    ) -> list[RetrievedChunk]:
        # OR-semantics so a natural-language question matches on any informative term.
        terms = sorted({w for w in words(query) if w not in STOPWORDS and _SAFE_WORD.match(w)})
        if not terms:
            return []
        with self._engine.connect() as connection:
            rows = connection.execute(
                text(
                    f"""
                    SELECT {_HIT_COLUMNS}, ts_rank_cd(c.tsv, q.query) AS score
                    FROM chunks c
                    JOIN documents d ON d.id = c.document_id,
                         to_tsquery('english', :tsquery) AS q(query)
                    WHERE c.tsv @@ q.query AND d.status = 'active'
                      AND d.audience = ANY(CAST(:audiences AS text[]))
                    ORDER BY score DESC
                    LIMIT :k
                    """
                ),
                {
                    "tsquery": " | ".join(terms),
                    "audiences": [a.value for a in audiences],
                    "k": k,
                },
            ).all()
        return [_hit(r, keyword=float(r.score)) for r in rows]


def _with_id(record: DocumentRecord, document_id: UUID) -> DocumentRecord:
    from dataclasses import replace

    return replace(record, id=document_id)
