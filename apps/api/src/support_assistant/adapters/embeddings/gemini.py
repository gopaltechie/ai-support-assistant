"""Gemini embeddings via the google-genai SDK."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

from google import genai
from google.genai import types

from support_assistant.adapters._retry import call_with_retry

MAX_BATCH = 100


def _normalise(values: Sequence[float]) -> tuple[float, ...]:
    # Truncated (reduced-dimension) Gemini embeddings are not unit length.
    norm = math.sqrt(sum(v * v for v in values)) or 1.0
    return tuple(v / norm for v in values)


class GeminiEmbedder:
    def __init__(
        self, api_key: str, model: str = "gemini-embedding-001", dim: int = 768, client: Any = None
    ) -> None:
        self._client = client or genai.Client(api_key=api_key)
        self._model = model
        self._dim = dim

    @property
    def dim(self) -> int:
        return self._dim

    def embed_documents(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        vectors: list[tuple[float, ...]] = []
        for start in range(0, len(texts), MAX_BATCH):
            vectors.extend(self._embed(texts[start : start + MAX_BATCH], "RETRIEVAL_DOCUMENT"))
        return vectors

    def embed_query(self, text: str) -> tuple[float, ...]:
        return self._embed([text], "RETRIEVAL_QUERY")[0]

    def _embed(self, texts: Sequence[str], task_type: str) -> list[tuple[float, ...]]:
        config = types.EmbedContentConfig(task_type=task_type, output_dimensionality=self._dim)
        contents: Any = list(texts)
        response = call_with_retry(
            lambda: self._client.models.embed_content(
                model=self._model, contents=contents, config=config
            ),
            service="embedding service",
        )
        embeddings = response.embeddings or []
        if len(embeddings) != len(texts):
            raise ValueError("embedding count does not match input count")
        return [_normalise(e.values or []) for e in embeddings]
