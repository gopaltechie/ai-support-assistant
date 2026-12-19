"""FastAPI application factory."""

from __future__ import annotations

from fastapi import FastAPI

from support_assistant import __version__
from support_assistant.container import Container, build_container
from support_assistant.entrypoints.http.errors import install_error_handlers
from support_assistant.entrypoints.http.middleware import RequestContextMiddleware
from support_assistant.entrypoints.http.routes import health
from support_assistant.observability.logging import configure_logging


def create_app(container: Container | None = None) -> FastAPI:
    container = container or build_container()
    settings = container.settings
    configure_logging(settings.log_level, json_output=settings.log_json)

    app = FastAPI(
        title="AI Customer Support Assistant",
        version=__version__,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/openapi.json",
    )
    app.state.container = container
    app.add_middleware(RequestContextMiddleware)
    install_error_handlers(app)
    app.include_router(health.router)
    return app
