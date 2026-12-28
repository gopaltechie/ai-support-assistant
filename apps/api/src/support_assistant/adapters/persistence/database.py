"""SQLAlchemy engine construction and health probing."""

from __future__ import annotations

from sqlalchemy import Engine, create_engine, text


def create_db_engine(url: str) -> Engine:
    # pool_pre_ping drops stale connections; the short timeout keeps /readyz responsive.
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        connect_args={"connect_timeout": 3},
    )


def database_ready(engine: Engine) -> bool:
    with engine.connect() as connection:
        return bool(connection.execute(text("SELECT 1")).scalar_one() == 1)
