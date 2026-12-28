"""Rerankers. The lexical one is deterministic and dependency-free; the LLM one is optional."""

from __future__ import annotations

import json
import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import replace

from support_assistant.application.ports.llm import ChatMessage, LLMClient, LLMRequest, collect
from support_assistant.domain.documents import RetrievedChunk
from support_assistant.domain.text import bigrams, content_tokens


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


class LexicalReranker:
    """Relevance from IDF-weighted query coverage, heading match, phrase overlap and vector score.

    Term weights come from the candidate pool itself: a term present in every candidate says
    little about which one answers the question, a rare term says a lot.
    """

    def __init__(
        self,
        coverage_weight: float = 0.55,
        heading_weight: float = 0.15,
        phrase_weight: float = 0.10,
        vector_weight: float = 0.20,
    ) -> None:
        self._weights = (coverage_weight, heading_weight, phrase_weight, vector_weight)

    def rerank(self, query: str, candidates: Sequence[RetrievedChunk]) -> list[RetrievedChunk]:
        query_tokens = content_tokens(query)
        if not query_tokens or not candidates:
            return [replace(c, relevance=0.0) for c in candidates]
        query_terms = set(query_tokens)
        query_pairs = set(bigrams(query_tokens))
        coverage_w, heading_w, phrase_w, vector_w = self._weights

        doc_tokens = [content_tokens(" ".join((*c.heading_path, c.text))) for c in candidates]
        document_frequency = Counter(t for tokens in doc_tokens for t in set(tokens) & query_terms)
        n = len(candidates)
        weight = {t: math.log(1.0 + (n + 1.0) / (document_frequency[t] + 1.0)) for t in query_terms}
        total_weight = sum(weight.values())

        scored: list[RetrievedChunk] = []
        for candidate, tokens in zip(candidates, doc_tokens, strict=True):
            terms = set(tokens)
            coverage = sum(weight[t] for t in query_terms & terms) / total_weight
            heading_terms = set(content_tokens(" ".join(candidate.heading_path)))
            heading = sum(weight[t] for t in query_terms & heading_terms) / total_weight
            phrase = (
                len(query_pairs & set(bigrams(tokens))) / len(query_pairs) if query_pairs else 0.0
            )
            relevance = (
                coverage_w * coverage
                + heading_w * heading
                + phrase_w * phrase
                + vector_w * _clamp(candidate.vector_score)
            )
            scored.append(replace(candidate, relevance=round(_clamp(relevance), 4)))
        return sorted(scored, key=lambda c: (c.relevance, c.fused_score), reverse=True)


class LLMReranker:
    """Asks the LLM to score each candidate 0-10. Falls back to the input order on bad output."""

    _SYSTEM = (
        "You score how well each passage answers a customer question. "
        "Reply with only a JSON array of numbers from 0 to 10, one per passage, in order."
    )

    def __init__(self, llm: LLMClient, fallback: LexicalReranker | None = None) -> None:
        self._llm = llm
        self._fallback = fallback or LexicalReranker()

    def rerank(self, query: str, candidates: Sequence[RetrievedChunk]) -> list[RetrievedChunk]:
        if not candidates:
            return []
        passages = "\n\n".join(f"[{i}] {c.text[:900]}" for i, c in enumerate(candidates))
        request = LLMRequest(
            system=self._SYSTEM,
            messages=(ChatMessage("user", f"Question: {query}\n\nPassages:\n{passages}"),),
            temperature=0.0,
            max_output_tokens=256,
        )
        try:
            scores = json.loads(collect(self._llm.stream(request)).text.strip())
            if not (isinstance(scores, list) and len(scores) == len(candidates)):
                raise ValueError("unexpected score list")
            rescored = [
                replace(c, relevance=round(_clamp(float(s) / 10.0), 4))
                for c, s in zip(candidates, scores, strict=True)
            ]
        except (ValueError, TypeError):
            return self._fallback.rerank(query, candidates)
        return sorted(rescored, key=lambda c: (c.relevance, c.fused_score), reverse=True)
