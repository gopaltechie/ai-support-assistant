"""FastAPI application factory."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from support_assistant import __version__
from support_assistant.container import Container, build_container
from support_assistant.entrypoints.http.errors import install_error_handlers
from support_assistant.entrypoints.http.middleware import RequestContextMiddleware
from support_assistant.entrypoints.http.origin import OriginCheckMiddleware
from support_assistant.entrypoints.http.routes import admin, agent, auth, chat, handoff, health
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
    # Added innermost-first: CORS answers preflights, then the origin check, then request context.
    app.add_middleware(OriginCheckMiddleware, allowed_origins=settings.allowed_origins)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Content-Type"],
    )
    app.add_middleware(RequestContextMiddleware)
    install_error_handlers(app)
    for router in (
        health.router,
        auth.router,
        chat.router,
        handoff.router,
        agent.router,
        admin.router,
    ):
        app.include_router(router)
    return app
