.DEFAULT_GOAL := help
UV      := python -m uv
API     := $(UV) run --directory apps/api
COMPOSE := docker compose -f infra/docker-compose.yml --env-file .env

.PHONY: web-install web-dev web-check help install up down migrate seed ingest ask sample-docs dev test test-integration lint typecheck arch eval eval-gemini eval-sweep check

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-18s %s\n", $$1, $$2}'

install: ## Install Python dependencies (workspace)
	$(UV) sync --all-packages --all-groups

up: ## Start Postgres + pgvector
	$(COMPOSE) up -d --wait db

down: ## Stop containers
	$(COMPOSE) down

migrate: ## Apply database migrations
	$(API) alembic upgrade head

seed: ## Create development accounts and mock CRM data (refuses in production)
	$(API) support-assistant seed-users
	$(API) support-assistant seed-crm

ingest: ## Ingest the sample knowledge base (or DIR=path)
	$(API) support-assistant ingest $(or $(DIR),../../data/sample_docs)

ask: ## Ask a question as an anonymous visitor: make ask Q="How long do I have to return a Hub?"
	$(API) support-assistant ask "$(Q)"

sample-docs: ## Regenerate the sample documents
	$(API) python ../../scripts/generate_sample_docs.py

dev: ## Run the API with auto-reload
	$(API) uvicorn support_assistant.entrypoints.http.app:create_app --factory --reload --port 8000

test: ## Unit tests (no database needed)
	$(API) pytest -m "not integration"
	$(EVALS) pytest

eval: ## Run the evaluation suites and quality gates (offline, no API key)
	$(EVALS) support-evals run

eval-gemini: ## Same suites against Gemini (needs GEMINI_API_KEY)
	$(EVALS) support-evals run --profile gemini --judge --report reports/gemini.json

eval-sweep: ## Calibrate the abstention threshold
	$(EVALS) support-evals sweep

test-integration: ## Tests that need Postgres (run `make up` first)
	$(API) pytest -m integration

EVALS := $(UV) run --directory packages/evals

lint: ## Ruff lint + format check
	$(API) ruff check .
	$(API) ruff format --check .
	$(EVALS) ruff check .
	$(EVALS) ruff format --check .

typecheck: ## mypy --strict
	$(API) mypy
	$(EVALS) mypy

arch: ## Enforce architecture (import-linter)
	$(API) lint-imports

web-install: ## Install web UI dependencies
	npm ci --prefix apps/web

web-dev: ## Run the chat UI at http://localhost:5173 (needs `make dev` too)
	npm run dev --prefix apps/web

web-check: ## Web UI: types, lint, tests, production build
	npm run typecheck --prefix apps/web
	npm run lint --prefix apps/web
	npm test --prefix apps/web
	npm run build --prefix apps/web

check: lint typecheck arch test eval ## Everything CI runs, minus integration
