"""Deterministic offline embedder (feature hashing). A test double, not a semantic model."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Sequence
from hashlib import blake2b

from support_assistant.domain.text import bigrams, content_tokens

BIGRAM_WEIGHT = 0.5


class HashingEmbedder:
    def __init__(self, dim: int = 768) -> None:
        self._dim = dim

    @property
    def dim(self) -> int:
        return self._dim

    def embed_documents(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        return [self._embed(t) for t in texts]

    def embed_query(self, text: str) -> tuple[float, ...]:
        return self._embed(text)

    def _embed(self, text: str) -> tuple[float, ...]:
        tokens = content_tokens(text)
        features: Counter[str] = Counter(tokens)
        pair_counts: Counter[str] = Counter(f"{a}_{b}" for a, b in bigrams(tokens))
        vector = [0.0] * self._dim
        for feature, count, weight in (
            *((f, c, 1.0) for f, c in features.items()),
            *((f, c, BIGRAM_WEIGHT) for f, c in pair_counts.items()),
        ):
            digest = blake2b(feature.encode(), digest_size=8).digest()
            index = int.from_bytes(digest[:4], "big") % self._dim
            sign = 1.0 if digest[4] & 1 else -1.0
            vector[index] += sign * weight * (1.0 + math.log(count))
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        return tuple(v / norm for v in vector)
