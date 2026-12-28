# ADR 0003: Hybrid retrieval with reranking and an abstention threshold

Status: accepted

## Context
Support content mixes natural-language policy text with exact tokens (plan names, error codes, SKUs). Pure vector search misses exact tokens; pure keyword search misses paraphrases. The assistant must also refuse to guess when nothing relevant exists.

## Decision
1. Retrieve candidates with vector search and full-text search independently.
2. Fuse with Reciprocal Rank Fusion (RRF).
3. Rerank the fused candidates (pluggable `Reranker`: lexical by default, LLM-based optional).
4. Apply a relevance threshold; below it the assistant says it does not know and offers escalation.
5. Every answer carries citations to document, section and page/slide/sheet.

The threshold and `k` values are tuned with the evaluation suite, not by hand.

## Alternatives considered
- **Vector-only:** simpler, but weaker on exact identifiers.
- **Always answer with the top-k:** produces confident answers from irrelevant context.

## Consequences
- Slightly higher latency and one more tunable; both are measured in the eval reports (recall@k, MRR, abstention accuracy, p50/p95 latency).
