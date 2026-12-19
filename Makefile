.DEFAULT_GOAL := help
UV      := python -m uv
API     := $(UV) run --directory apps/api
COMPOSE := docker compose -f infra/docker-compose.yml --env-file .env

.PHONY: help install up down migrate seed ingest dev test test-integration lint typecheck arch eval check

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

dev: ## Run the API with auto-reload
	$(API) uvicorn support_assistant.entrypoints.http.app:create_app --factory --reload --port 8000

test: ## Unit tests (no database needed)
	$(API) pytest -m "not integration"

test-integration: ## Tests that need Postgres (run `make up` first)
	$(API) pytest -m integration

lint: ## Ruff lint + format check
	$(API) ruff check .
	$(API) ruff format --check .

typecheck: ## mypy --strict
	$(API) mypy

arch: ## Enforce architecture (import-linter)
	$(API) lint-imports

check: lint typecheck arch test ## Everything CI runs, minus integration
