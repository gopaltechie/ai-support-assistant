# AI Customer Support Assistant

An assistant that answers customer questions from company documents (RAG) and, after sign-in, from the customer's own account records. It cites its sources, declines to guess, and hands off to a human when it cannot help safely.

**Status:** under active development; see [docs/plan.md](docs/plan.md) for the phased plan.

## What it does

- **Answers from documents** (PDF, Word, Excel, PowerPoint, OpenDocument, RTF, HTML, text, Markdown, CSV) with citations to file and page.
- **Answers account questions** (orders, subscription, tickets) for the signed-in customer only.
- **Escalates** to a human with a summary when the customer asks, confidence is low, or policy requires it.
- **Is measured**: an evaluation suite scores retrieval, groundedness, safety and escalation on every change.

## Architecture in one minute

A modular monolith with ports and adapters; the core never imports a framework or vendor SDK, and CI enforces that. Details: [docs/architecture.md](docs/architecture.md) and the [decision records](docs/adr/).
Evaluation method, metrics and gates: [docs/evaluation.md](docs/evaluation.md). Security model: [docs/security.md](docs/security.md). Escalation and the agent desk: [docs/escalation.md](docs/escalation.md). Operating it: [docs/runbook.md](docs/runbook.md) and [docs/pilot.md](docs/pilot.md).

```
apps/api         FastAPI service (domain, application, agent, adapters, entrypoints)
apps/web         React + Vite + TypeScript + shadcn/ui chat interface and agent desk
packages/evals   evaluation datasets, metrics and runner
infra            docker compose (Postgres + pgvector)
docs             plan, architecture, ADRs, runbook
```

## Quick start

Requirements: Python 3.12+, [uv](https://docs.astral.sh/uv/), Docker, `make`.

```bash
cp .env.example .env     # defaults run fully offline (no API key needed)
make install
make up                  # Postgres + pgvector
make migrate
make check               # lint, types, architecture rules, unit tests
make ingest              # load the sample knowledge base (all 12 file formats)
make seed                # development accounts and mock CRM data (data/seed/)
make ask Q="How long do I have to return a Hub?"
make eval                # quality gates (retrieval, answers, abstention, leaks)
make dev                 # http://localhost:8000/docs
```

Chat UI (Node 22+ and npm):

```bash
make web-install
make web-dev             # http://localhost:5173, proxies /v1 to the API on :8000
make web-check           # types, lint, tests, production build
```

The dev server proxies the API, so the session cookie stays same-origin. Sign in with a seeded
development account (`data/seed/users.json`); staff accounts also get an agent desk at `#/agent`.

Switch to Gemini by setting `LLM_PROVIDER=gemini`, `EMBEDDING_PROVIDER=gemini` and `GEMINI_API_KEY` in `.env`. `LLM_MODEL` defaults to `gemini-3.5-flash`.

## Common commands

| Command | Purpose |
|---|---|
| `make check` | Lint, type-check, architecture contracts, unit tests |
| `make test-integration` | Tests that need Postgres |
| `make migrate` | Apply database migrations |
| `make help` | List all targets |
