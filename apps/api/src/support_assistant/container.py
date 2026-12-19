"""Composition root: the only place where ports are bound to adapters."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from sqlalchemy import Engine

from support_assistant.adapters.clock import SystemClock
from support_assistant.adapters.persistence.database import create_db_engine, database_ready
from support_assistant.application.ports.clock import Clock
from support_assistant.config import Settings, get_settings

ReadinessCheck = Callable[[], bool]


@dataclass
class Container:
    settings: Settings
    clock: Clock
    engine: Engine | None = None
    readiness_checks: dict[str, ReadinessCheck] = field(default_factory=dict)


def build_container(settings: Settings | None = None) -> Container:
    settings = settings or get_settings()
    container = Container(settings=settings, clock=SystemClock())
    if settings.storage_backend == "postgres":
        engine = create_db_engine(settings.database_url)
        container.engine = engine
        container.readiness_checks["database"] = lambda: database_ready(engine)
    return container
