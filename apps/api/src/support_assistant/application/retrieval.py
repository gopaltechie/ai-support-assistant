"""Hybrid retrieval: vector + keyword search, reciprocal-rank fusion, rerank, abstain."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field, replace
from uuid import UUID

from support_assistant.application.ports.retrieval import ChunkStore, Embedder, Reranker
from support_assistant.domain.documents import Audience, RetrievedChunk

RRF_K = 60


@dataclass(frozen=True, slots=True)
class RetrievalSettings:
    candidates: int = 20  # per retriever
    rerank_pool: int = 12  # fused candidates passed to the reranker
    top_k: int = 5
    min_relevance: float = 0.30  # below this the assistant abstains


@dataclass(frozen=True, slots=True)
class RetrievalResult:
    query: str
    chunks: tuple[RetrievedChunk, ...]  # relevant enough to answer from, best first
    considered: tuple[RetrievedChunk, ...] = field(default=())  # everything reranked

    @property
    def confident(self) -> bool:
        return bool(self.chunks)


def reciprocal_rank_fusion(
    vector_hits: list[RetrievedChunk], keyword_hits: list[RetrievedChunk]
) -> list[RetrievedChunk]:
    """Merge two ranked lists; scores of the same chunk from each retriever are combined."""
    merged: dict[UUID, RetrievedChunk] = {}
    fused: dict[UUID, float] = {}
    for hits in (vector_hits, keyword_hits):
        for rank, hit in enumerate(hits, start=1):
            fused[hit.chunk_id] = fused.get(hit.chunk_id, 0.0) + 1.0 / (RRF_K + rank)
            existing = merged.get(hit.chunk_id)
            merged[hit.chunk_id] = (
                hit
                if existing is None
                else replace(
                    existing,
                    vector_score=max(existing.vector_score, hit.vector_score),
                    keyword_score=max(existing.keyword_score, hit.keyword_score),
                )
            )
    ordered = sorted(merged, key=lambda cid: fused[cid], reverse=True)
    return [replace(merged[cid], fused_score=round(fused[cid], 6)) for cid in ordered]


class RetrievalService:
    def __init__(
        self,
        store: ChunkStore,
        embedder: Embedder,
        reranker: Reranker,
        settings: RetrievalSettings | None = None,
    ) -> None:
        self._store = store
        self._embedder = embedder
        self._reranker = reranker
        self._settings = settings or RetrievalSettings()

    @property
    def settings(self) -> RetrievalSettings:
        return self._settings

    def search(self, query: str, audiences: Collection[Audience]) -> RetrievalResult:
        cfg = self._settings
        if not query.strip() or not audiences:
            return RetrievalResult(query=query, chunks=())
        vector_hits = self._store.vector_search(
            self._embedder.embed_query(query), cfg.candidates, audiences
        )
        keyword_hits = self._store.keyword_search(query, cfg.candidates, audiences)
        pool = reciprocal_rank_fusion(vector_hits, keyword_hits)[: cfg.rerank_pool]
        reranked = self._reranker.rerank(query, pool)
        relevant = tuple(c for c in reranked if c.relevance >= cfg.min_relevance)[: cfg.top_k]
        return RetrievalResult(query=query, chunks=relevant, considered=tuple(reranked))
