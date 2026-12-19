# Architecture

## Context

```mermaid
flowchart LR
  Customer([Customer]) --> Web[React chat UI]
  Agent([Support agent]) --> Web
  Web -->|HTTPS, cookie session| API[FastAPI service]
  API --> PG[(Postgres + pgvector)]
  API --> LLM[[Gemini API]]
  API -. later .-> CRM[[Real CRM]]
```

## Layers (dependencies point inward)

```mermaid
flowchart TB
  E[entrypoints: HTTP, CLI] --> C[container: composition root]
  C --> A[adapters: Gemini, pgvector, mock CRM, loaders, repositories]
  A --> G[agent: orchestrator, tools, prompts]
  G --> P[application: use cases + ports]
  P --> D[domain: entities, policies, errors]
```

`import-linter` fails CI if a lower layer imports a higher one, if the core imports a framework or vendor SDK, or if two adapter packages import each other.

## Answering a verified account question

```mermaid
sequenceDiagram
  participant U as Customer
  participant API as HTTP entrypoint
  participant Auth as Auth use case
  participant O as Orchestrator
  participant L as LLM
  participant CRM as CRMClient
  U->>API: message + session cookie
  API->>Auth: resolve session
  Auth-->>API: VerifiedCustomer (server-side)
  API->>O: message, request context
  O->>L: prompt + tool specs (no customer id parameter)
  L-->>O: call get_my_orders()
  O->>CRM: get_orders(VerifiedCustomer)
  CRM-->>O: typed, trimmed result
  O->>L: tool result as quoted data
  L-->>O: answer text
  O-->>API: answer + citations + trace
  API-->>U: SSE stream
```

## Data

Documents, chunks (embedding + tsvector), users, sessions, conversations, messages, handoffs, audit log, and the mock CRM tables all live in one Postgres schema, managed by Alembic.

## Operations

- `GET /healthz` (liveness), `GET /readyz` (dependency checks).
- Structured JSON logs with a request ID on every line.
- Configuration is environment-only and validated at startup (`Settings`).
