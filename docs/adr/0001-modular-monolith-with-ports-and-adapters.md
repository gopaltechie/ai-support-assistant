# ADR 0001: Modular monolith with ports and adapters

Status: accepted

## Context
The system has a handful of cohesive capabilities (retrieval, authentication, CRM access, escalation, evaluation) and a small team. It integrates with technologies that are likely to change: the LLM provider, the CRM, the vector store.

## Decision
One deployable API service, organised as hexagonal layers:

`entrypoints` → `container` → `adapters` → `agent` → `application` → `domain`

- `domain`: entities, value objects, policies, errors. No I/O.
- `application`: use cases and the ports (Protocols) they depend on.
- `agent`: orchestration of the LLM, tools and conversation policy.
- `adapters`: concrete implementations (Gemini, pgvector, mock CRM, file loaders, Postgres repositories).
- `container.py`: the only place ports are bound to adapters.

The rule is enforced in CI by `import-linter` (layering, framework-free core, adapters independent of each other).

## Alternatives considered
- **Microservices:** operational cost with no scaling or ownership benefit at this size.
- **Framework-centric layout (routers calling ORM directly):** fastest to start, but couples business rules to FastAPI/SQLAlchemy and makes swapping the LLM or CRM a rewrite.

## Consequences
- Swapping a vendor is an adapter plus configuration change, verified by contract tests.
- Unit tests run against in-memory adapters in milliseconds.
- Slightly more files up front; every abstraction must justify a real seam.
