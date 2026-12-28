from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from support_assistant.adapters.persistence.database import create_db_engine
from support_assistant.config import Settings
from support_assistant.container import build_container
from support_assistant.entrypoints.http.app import create_app

pytestmark = pytest.mark.integration


def test_pgvector_extension_is_installed(db_url: str) -> None:
    engine = create_db_engine(db_url)
    with engine.connect() as connection:
        extension = connection.execute(
            text("SELECT extname FROM pg_extension WHERE extname = 'vector'")
        ).scalar_one_or_none()
    assert extension == "vector"


def test_readiness_reports_database_up(db_url: str) -> None:
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None, app_env="test", storage_backend="postgres", database_url=db_url
    )
    client = TestClient(create_app(build_container(settings)))
    response = client.get("/readyz")
    assert response.status_code == 200
    assert response.json()["checks"] == {"database": True}


def test_readiness_reports_database_down() -> None:
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        app_env="test",
        storage_backend="postgres",
        database_url="postgresql+psycopg://x:x@127.0.0.1:1/none",
    )
    client = TestClient(create_app(build_container(settings)))
    assert client.get("/readyz").status_code == 503
