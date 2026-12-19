from __future__ import annotations

import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError

from support_assistant.adapters.memory.chunkstore import InMemoryChunkStore
from support_assistant.application.ingest_directory import ingest_directory
from support_assistant.config import Settings
from support_assistant.container import build_container
from support_assistant.entrypoints.http.app import create_app
from tests.fakes import SAMPLE_DIR, make_ingest

API_ROOT = Path(__file__).resolve().parents[1]
TEST_DB_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://support:support@localhost:5434/support_assistant_test",
)


@pytest.fixture(scope="session")
def db_url() -> str:
    """Migrated test database. Integration tests are skipped when Postgres is unreachable."""
    engine = create_engine(TEST_DB_URL, connect_args={"connect_timeout": 2})
    try:
        with engine.connect():
            pass
    except OperationalError:
        pytest.skip("Postgres not reachable; run `make up`")
    finally:
        engine.dispose()
    cfg = AlembicConfig(str(API_ROOT / "alembic.ini"))
    cfg.set_main_option(
        "script_location", str(API_ROOT / "src/support_assistant/adapters/persistence/migrations")
    )
    os.environ["ALEMBIC_DATABASE_URL"] = TEST_DB_URL
    command.upgrade(cfg, "head")
    return TEST_DB_URL


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        app_env="test",
        storage_backend="memory",
        llm_provider="heuristic",
        embedding_provider="hashing",
    )


@pytest.fixture
def client(settings: Settings) -> TestClient:
    return TestClient(create_app(build_container(settings)))


@pytest.fixture(scope="session")
def sample_store() -> InMemoryChunkStore:
    """The sample knowledge base (all formats) ingested into an in-memory store."""
    store = InMemoryChunkStore()
    report = ingest_directory(SAMPLE_DIR, make_ingest(store))
    assert report.ok and not report.skipped, [r.error for r in report.results if r.error]
    return store
