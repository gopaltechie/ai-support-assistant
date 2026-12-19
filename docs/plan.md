# AI Customer Support Assistant — Implementation Plan

Status: **planning only, nothing implemented yet.**

## 1. Goal and scope

An assistant that answers customer questions using:
- **Company documents** (policies, product docs, FAQs) via RAG.
- **Customer records** (orders, subscription, tickets) via CRM integration.

It must verify who the customer is before exposing personal data, hand off to a human when it can't help safely, and be measured by an evaluation suite.

## 2. Chosen stack

| Area | Choice |
|---|---|
| LLM | **Gemini 3.5** (Google), behind a provider-agnostic `LLMClient` interface. Exact model ID comes from the `LLM_MODEL` env var, confirmed against Google's docs at Phase 0 |
| Embeddings | Gemini embedding model (configurable via `EMBEDDING_MODEL`); swappable |
| Backend | Python 3.12 + FastAPI |
| Database | **Postgres + pgvector, run with Docker Compose**; also holds sessions, audit logs and eval results |
| Frontend | **React + Vite + TypeScript + shadcn/ui** (Tailwind) chat interface |
| CRM | **Mock CRM only for now** (Postgres-backed seeded data), behind a `CRMClient` interface so a real CRM can be added later |
| Auth | **Simple username + password** (argon2 hashing, server-side sessions or short-lived JWT in an HttpOnly cookie) |
| Channel | **Web chat only** (initial release) |
| Document formats | PDF, Word (.docx/.doc), Excel (.xlsx/.xls), PowerPoint (.pptx/.ppt), OpenDocument (.odt/.ods/.odp), RTF, HTML, plain text, Markdown, CSV |
| Reranker | Cross-encoder or LLM-based reranker, swappable |
| Tooling | `uv` (Python deps + lockfile), `ruff` (lint/format), `mypy --strict`, `npm`, ESLint, Prettier, TypeScript `strict`, pre-commit hooks |
| Tests/CI | pytest, Vitest, Playwright (UI smoke), GitHub Actions (lint, types, tests, evals) |

Rule: no vendor SDK is imported outside `adapters/`, so changing the model, vector store or CRM later is a config and adapter change.

## 3. Architecture

### 3.1 Principles

- **Modular monolith.** One API service, one web app, one Postgres. No microservices, queues or orchestration platforms at this scale.
- **Ports and adapters (hexagonal).** The core defines interfaces (`LLMClient`, `Retriever`, `CRMClient`, `DocumentLoader`, repositories, `Clock`). Gemini, pgvector and the mock CRM are adapters. **Dependency rule:** `domain` and `application` never import adapters or frameworks; dependencies point inward.
- **Single composition root.** All wiring happens in `container.py`; no hidden globals. Tests substitute fake adapters.
- **Make illegal states unrepresentable.** CRM ports accept only a `VerifiedCustomer` value that the auth layer alone can construct. Model output can never become a customer ID, so a cross-customer read is impossible by design, not just guarded by a check.
- **Restraint.** No abstraction without a real seam or a second use; no frameworks that don't earn their place.
- **Evidence over claims.** Quality and safety statements are backed by tests or eval metrics.

### 3.2 Runtime view

```
React + shadcn/ui chat ──► FastAPI
                             │
                             ├─ Auth service ──► tier: anonymous | verified
                             ├─ Orchestrator (agent loop, Gemini function calling)
                             │     ├─ tool: search_docs     ──► RAG ──► pgvector
                             │     ├─ tool: get_customer_*  ──► CRM adapter (verified only)
                             │     └─ tool: escalate        ──► handoff/ticket service
                             ├─ Guardrails (input and output)
                             └─ Audit log + tracing
Offline: ingestion pipeline, eval harness
```

Key rule: **the model never decides who the customer is.** The server binds the verified `customer_id` to the session. CRM tools take no customer ID from the model, so they can only read the current customer's data.

## 4. Components

### A. RAG (company documents)
- **Ingestion:** a loader per format behind a common `DocumentLoader` interface, producing normalized text plus structure (headings, tables, page/slide/sheet numbers). Metadata per doc: source, version, audience (public / customer), last-updated.
  - **PDF:** text extraction (PyMuPDF or pdfplumber); OCR fallback (Tesseract) for scanned pages; tables kept as Markdown.
  - **Word / PowerPoint / Excel:** `python-docx`, `python-pptx`, `openpyxl`. Slides keep slide number and speaker notes; sheets keep sheet name and are chunked by row groups with header row repeated.
  - **Legacy and other Office formats (.doc, .xls, .ppt, .odt/.ods/.odp, .rtf):** converted to modern formats with headless LibreOffice, then parsed as above. (Alternative: a single library such as Docling or Unstructured; decide in Phase 1 by comparing extraction quality on real samples.)
  - **Text, Markdown, HTML, CSV:** parsed directly; HTML boilerplate stripped.
  - **Unsupported or failed files:** logged in an ingestion report, never silently skipped.
  - Input via a watched folder and an admin upload endpoint; per-file page/slide/sheet reference is stored so citations can point to "file, page 3".
- **Chunking:** structure-aware by heading, ~300–500 tokens, overlap, title path kept in each chunk.
- **Retrieval:** hybrid (BM25 via Postgres full-text + vectors), rerank, keep top 5–8. Audience metadata filter so internal-only docs never reach customers.
- **Generation:** answers cite sources. Below a confidence threshold, say "I don't know" and offer escalation.
- **Freshness:** incremental re-indexing by content hash; deprecate superseded docs.

### B. Customer authentication
- **Anonymous tier:** documents only, no personal data.
- **Verified tier:** unlocks CRM reads after username + password login.
  - `users` table (username, argon2 password hash, `customer_id` link to the mock CRM). Seeded test users, no self-registration in v1.
  - Login endpoint issues an HttpOnly, Secure, SameSite cookie session; logout and expiry supported.
  - Brute-force protection: rate limiting and temporary lockout after repeated failures; generic error messages.
  - Server derives `customer_id` from the session, never from the chat message.
- **Later (out of scope now):** SSO/OIDC, OTP/MFA, password reset flow, step-up checks for sensitive actions. Until then, sensitive actions (change email, refunds) are routed to a human.
- **Safeguards:** masked identifiers, PII-free logs, immunity to "I am customer 123" style prompt injection.

### C. CRM integration
- **Interface:** `get_profile`, `get_orders`, `get_tickets`, `get_subscription`, `create_ticket` (read-heavy; writes limited to tickets/notes initially).
- **Behavior:** least-privilege credentials, timeouts and retries, short-TTL cache, field allowlist, typed and trimmed tool results treated as untrusted data.
- **Mock only for now:** tables in the same Postgres (`crm_customers`, `crm_orders`, `crm_subscriptions`, `crm_tickets`) populated by `scripts/seed_mock_crm.py` with edge cases (no orders, multiple accounts, suspended account, overdue invoice). Escalation tickets are written to `crm_tickets`.
- A real CRM (HubSpot, Salesforce, Zendesk) is deferred; only the `CRMClient` interface is kept clean for it.

### D. Escalation
- **Triggers:** user asks for a human; low retrieval confidence or repeated failures; negative sentiment or legal/churn keywords; policy-restricted topics (large refunds, account closure, security incidents); auth failure on an account-specific request.
- **Handoff:** ticket with conversation summary, intent, what was tried, retrieved docs and priority, so the customer never repeats themselves.
- **Fallbacks:** clear message with expected response time; offline-hours handling.
- **Agent feedback:** agents rate AI answers; ratings feed the eval sets.

### E. Evaluation
Built before heavy prompt iteration.
- **Datasets (~150–300 cases to start):** answerable-from-docs, unanswerable, account questions with mock-CRM ground truth, auth-boundary attacks (cross-customer access, document/CRM injection), escalate / don't-escalate cases.
- **Metrics:** retrieval recall@k and MRR; groundedness, correctness and citation accuracy (LLM-as-judge with rubric, calibrated against human labels); **0 cross-customer leaks and 0 PII exposure**; escalation precision/recall; latency p50/p95; cost per conversation.
- **Process:** suite runs in CI on every PR with regression thresholds; production feedback loop with weekly sampled review.

### F. Chat interface (React + shadcn/ui)
- Components: chat thread, message composer, streaming responses, citation chips/popovers, sign-in/verification dialog, "talk to a human" action, escalation status banner, loading and error states.
- shadcn building blocks: `ScrollArea`, `Card`, `Button`, `Input`/`Textarea`, `Dialog`, `Badge`, `Tooltip`, `Sonner` toasts, `Skeleton`.
- Streaming via SSE from FastAPI; typed API client generated from the OpenAPI schema.
- Accessibility: keyboard navigation, ARIA live region for new messages, dark/light themes.
- A small agent handoff view (list of escalated conversations with summaries) comes after the customer chat.

### G. Infrastructure (Docker Compose)
- `docker-compose.yml` with the `pgvector/pgvector` Postgres image, a named volume, healthcheck and an init script that runs `CREATE EXTENSION vector`.
- Optional services added later: `api` and `web` containers.
- `.env.example` documents `DATABASE_URL`, `GEMINI_API_KEY`, `LLM_MODEL`, `EMBEDDING_MODEL`, `JWT_SECRET`, CRM credentials. Real secrets are never committed.
- Migrations via Alembic.

### H. Cross-cutting engineering standards
- **Python:** full type hints (`mypy --strict`), `ruff`, Pydantic models at the edges, frozen dataclasses in the domain, `async` only where I/O requires it.
- **TypeScript:** `strict` mode, feature-based folders, API client generated from the OpenAPI schema so the contract cannot drift.
- **Errors:** typed domain exceptions mapped to RFC 7807 problem-details at the HTTP edge; no bare `except`, no leaked stack traces.
- **API:** versioned under `/v1`, request ID on every call, consistent error and pagination shapes, OpenAPI as the source of truth.
- **Config:** 12-factor, one validated settings object (`pydantic-settings`) that fails fast at startup.
- **Prompts as artifacts:** versioned prompt files under `agent/prompts/`, exercised by the eval suite, never inline strings.
- **Observability:** structured JSON logs with correlation IDs; one trace per conversation covering retrieval, tool calls, tokens and latency.
- **Database:** Alembic migrations, real constraints and indexes, explicit audit-log schema.
- **Code hygiene:** no `utils.py` catch-alls, no business logic in route handlers or React components, no commented-out code or stray TODOs, files kept small and focused.

### I. Testing strategy
- **Unit:** domain and use cases with fake adapters; runs in milliseconds.
- **Contract:** one shared suite run against every adapter of a port (fake and real), so swapping is safe.
- **Integration:** real Postgres via Compose.
- **Security:** dedicated suite for the auth boundary and injection.
- **Evals:** a first-class package run in CI with regression thresholds.

### J. Developer experience
- One-command workflows via `Makefile`: `make up`, `make seed`, `make ingest`, `make test`, `make eval`, `make lint`.
- Pre-commit hooks and CI mirror the same checks.
- README: problem statement, architecture diagram, quick start. Detail lives in `docs/`.

## 5. Security and compliance
- Treat documents and CRM data as data, never instructions (prompt-injection defense).
- Output filter for PII patterns and secrets.
- Immutable audit log of every CRM read (who, what, why).
- Per-session and per-IP rate limits.
- Retention policy and deletion support (GDPR/CCPA).
- Secrets only via environment variables.

## 6. Phases

| Phase | Deliverable | Done when |
|---|---|---|
| 0. Foundation | Monorepo skeleton (layers, ports, composition root), typed config, tooling (ruff, mypy, pre-commit, Makefile), Docker Compose Postgres+pgvector, Alembic, CI, LLM model ID confirmed, first ADRs | `make up` works, CI (lint, types, tests) is green, architecture dependency rule enforced by an import-linter check |
| 1. RAG core | Multi-format ingestion (PDF, Office, OpenDocument, RTF, HTML, text, Markdown, CSV), hybrid retrieval, cited answers via Gemini (API/CLI) | Every supported format ingests from a sample set; recall@5 meets target |
| 2. Eval harness | Datasets, metrics, CI gating | Baseline scores recorded |
| 3. Auth | Anonymous/verified tiers, username + password login, cookie session, lockout, session binding | Cross-customer access tests all pass |
| 4. CRM | `CRMClient` interface, mock CRM (seeded Postgres tables), scoped tools, audit log | Account questions correct in evals |
| 5. Escalation | Triggers, handoff ticket, agent queue | Escalation precision/recall meet targets |
| 6. Chat UI | React + shadcn/ui chat, streaming, citations, verify dialog (can start in parallel with Phase 3 once the API contract exists) | UI smoke tests pass |
| 7. Hardening | Guardrails, rate limits, tracing, red-team | 0 leaks in red-team run |
| 8. Pilot | Shadow mode, small traffic share, feedback loop | Thresholds hold on real traffic |

### Implementation status

Phases 0 to 8 are implemented on `develop`. Where the delivered scope differs from the table above:

- **Phase 5:** the "auth failure on an account-specific request" trigger is deliberately omitted (asking the customer to sign in is the right response). Handoffs live in their own table rather than `crm_tickets`; a real helpdesk sink is deferred with the real CRM.
- **Phase 7:** tracing is per-request logs plus the agent step trace and Prometheus metrics; OpenTelemetry spans are not wired.
- **Phase 8:** the pilot mechanics (staged rollout, shadow drafts, review sampling, feedback export, runbook) are built; the pilot itself, and the evaluation run against the live model, have not happened. See [pilot.md](pilot.md).

## 7. Proposed repo layout

```
ai-support-assistant/
├─ apps/
│  ├─ api/
│  │  ├─ src/support_assistant/
│  │  │  ├─ domain/          entities, value objects, policies, typed errors (no I/O)
│  │  │  ├─ application/     use cases: AnswerQuestion, Authenticate, Escalate, IngestDocument
│  │  │  │  └─ ports/        Protocols: llm, retriever, crm, loaders, repositories
│  │  │  ├─ agent/           orchestrator, tools, prompts/ (versioned files)
│  │  │  ├─ adapters/
│  │  │  │  ├─ llm/          gemini.py, fake.py
│  │  │  │  ├─ vectorstore/  pgvector.py
│  │  │  │  ├─ crm/          mock_crm.py
│  │  │  │  ├─ loaders/      pdf.py, office.py, text.py, ...
│  │  │  │  └─ persistence/  SQLAlchemy repositories, Alembic migrations
│  │  │  ├─ entrypoints/     http/ (routers, schemas, deps, middleware), cli/
│  │  │  ├─ observability/   logging, tracing, metrics
│  │  │  ├─ config.py        typed settings
│  │  │  └─ container.py     composition root
│  │  ├─ tests/              unit/ integration/ contract/ security/
│  │  └─ pyproject.toml
│  └─ web/                   React + Vite + TS + shadcn/ui
│     └─ src/                features/chat, features/auth, components/ui, lib/api
├─ packages/
│  └─ evals/                 datasets/, metrics/, judges/, runner, reports/
├─ infra/                    docker-compose.yml, db init scripts
├─ docs/                     plan.md, architecture.md, adr/, runbook.md
├─ scripts/                  seed_mock_crm.py, ingest.py
├─ .github/workflows/        ci.yml
├─ Makefile
├─ .env.example
└─ README.md
```

Note: the layers above map to the components in section 4 (RAG, auth, CRM, escalation, guardrails each live as use cases/policies in the core, with their infrastructure under `adapters/`).

## 8. Risks

- **Cross-customer data leakage:** server-side identity binding and dedicated security tests.
- **Hallucinated policy answers:** citations, confidence threshold, groundedness evals.
- **Stale documents:** versioned incremental ingestion.
- **CRM latency or outages:** timeouts, graceful degradation, escalation.
- **Eval drift:** calibrate judge against human labels.
- **Model change (Gemini 3.5 now, maybe another later):** provider-agnostic `LLMClient`, and the eval suite doubles as the regression check when swapping models.
- **Architecture erosion:** an import-linter rule in CI enforces the dependency direction (domain and application cannot import adapters or frameworks).
- **Over-engineering:** every new abstraction needs a real seam or second use; reviewed against the "restraint" principle.

## 9. Decisions made and open items

**Decided:**
- CRM: mock only for now.
- Auth: simple username + password.
- Channel: web chat only.
- Documents: PDFs, almost all Office formats, text, Markdown.

**Still open (not blocking Phase 0):**
1. Expected document volume (affects chunking cost and index sizing).
2. Whether scanned PDFs / images need OCR from day one (plan assumes yes, as a fallback).
3. Whether documents need per-customer or per-tier visibility, or all are public to logged-in users.
4. Who uploads and maintains documents (admin upload endpoint vs. watched folder).

## 10. Working conventions

- Git commit messages: **single line, no co-author trailers**, with a conventional prefix, e.g. `feat(rag): add hybrid retrieval`, `fix(auth): lock account after repeated failures`, `test(security): cover cross-customer access`.
- Small, focused commits and pull requests, one concern each; every phase lands as a series of reviewable steps.
- Architecture decisions are recorded as short ADRs in `docs/adr/` (decision, alternatives, reason). Planned first set: pgvector vs. dedicated vector DB; hybrid vs. pure vector retrieval; agent loop with tools vs. fixed pipeline; server-side identity binding; provider-agnostic LLM interface.
- No secrets, dead code or commented-out blocks in the repo.
