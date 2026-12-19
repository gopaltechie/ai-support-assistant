"""Pure-ASGI middleware: request IDs and security headers."""

from __future__ import annotations

import re
import time
import uuid

import structlog
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from support_assistant.observability.logging import get_logger

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{8,64}$")
_log = get_logger(__name__)

SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
    "Cache-Control": "no-store",
}


def _route_template(scope: Scope) -> str:
    """The matched route's path template, so metric labels stay a small fixed set."""
    route = scope.get("route")
    path = getattr(route, "path", None)
    return path if isinstance(path, str) else "unmatched"


class RequestContextMiddleware:
    """Assigns a request ID, binds it to the log context and adds security headers."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    @staticmethod
    def _record(scope: Scope, status: int, elapsed: float) -> None:
        container = getattr(scope.get("app"), "state", None)
        telemetry = getattr(getattr(container, "container", None), "telemetry", None)
        if telemetry is not None:
            telemetry.request(scope["method"], _route_template(scope), status, elapsed)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = dict(scope["headers"]).get(b"x-request-id", b"").decode("latin-1")
        request_id = incoming if _REQUEST_ID_RE.match(incoming) else uuid.uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)
        started = time.perf_counter()
        status_holder = {"status": 0}

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                for name, value in SECURITY_HEADERS.items():
                    headers.setdefault(name, value)
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            elapsed = time.perf_counter() - started
            _log.info(
                "request",
                method=scope["method"],
                path=scope["path"],
                status=status_holder["status"],
                duration_ms=round(elapsed * 1000, 1),
            )
            self._record(scope, status_holder["status"], elapsed)
            structlog.contextvars.clear_contextvars()
