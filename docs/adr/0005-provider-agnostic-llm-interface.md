# ADR 0005: Provider-agnostic LLM interface; Gemini first

Status: accepted

## Context
The first target model is Gemini 3.5 (`gemini-3.5-flash`, configurable). Model lineups and pricing change quickly, and quality must be re-validated whenever the model changes.

## Decision
- The core depends on `LLMClient` / `Embedder` ports with provider-neutral message, tool-call and usage types. Provider-specific payloads that must round-trip (for example Gemini thought signatures on function calls) travel as an opaque field the orchestrator echoes back untouched.
- The Gemini SDK is imported only inside `adapters/llm` and `adapters/embeddings`.
- Model IDs come from configuration (`LLM_MODEL`, `EMBEDDING_MODEL`).
- A deterministic offline implementation (`heuristic` LLM, `hashing` embedder) exists so tests, CI and evals run without credentials or network.
- The same evaluation suite is the regression gate when changing model or prompt.

## Alternatives considered
- **Use the vendor SDK throughout:** quickest, but swapping models becomes a cross-cutting refactor.
- **A heavyweight multi-provider framework:** adds a large dependency surface for one provider.

## Consequences
- Changing provider means one adapter plus configuration; the eval suite shows the quality delta.
- The offline implementations are test doubles; quality claims come from runs against the real model.
