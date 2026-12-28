"""RFC 7807 problem-details mapping for domain and unexpected errors."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from support_assistant.domain import errors as e
from support_assistant.observability.logging import get_logger

PROBLEM_JSON = "application/problem+json"

_STATUS_BY_ERROR: tuple[tuple[type[e.DomainError], int], ...] = (
    (e.ValidationFailed, 422),
    (e.NotFound, 404),
    (e.AuthenticationFailed, 401),
    (e.AccountLocked, 423),
    (e.Conflict, 409),
    (e.PermissionDenied, 403),
    (e.RateLimited, 429),
    (e.UnsupportedDocument, 415),
    (e.UpstreamUnavailable, 503),
)

_log = get_logger(__name__)


class Problem(BaseModel):
    type: str
    title: str
    status: int
    detail: str
    code: str
    request_id: str | None = None


def status_for(error: e.DomainError) -> int:
    for cls, status in _STATUS_BY_ERROR:
        if isinstance(error, cls):
            return status
    return 400


def _request_id(request: Request) -> str | None:
    value = getattr(request.state, "request_id", None)
    return value if isinstance(value, str) else None


def _problem(request: Request, status: int, code: str, title: str, detail: str) -> JSONResponse:
    body = Problem(
        type=f"urn:problem:{code}",
        title=title,
        status=status,
        detail=detail,
        code=code,
        request_id=_request_id(request),
    )
    return JSONResponse(body.model_dump(), status_code=status, media_type=PROBLEM_JSON)


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(e.DomainError)
    async def _domain(request: Request, exc: e.DomainError) -> JSONResponse:
        status = status_for(exc)
        response = _problem(
            request, status, exc.code, exc.code.replace("_", " ").title(), exc.message
        )
        if isinstance(exc, e.AccountLocked | e.RateLimited):
            response.headers["Retry-After"] = "60"
        return response

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        fields = ", ".join(
            ".".join(str(p) for p in err["loc"][1:]) or "body" for err in exc.errors()
        )
        return _problem(
            request, 422, "validation_failed", "Validation Failed", f"Invalid: {fields}"
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
        return _problem(
            request, exc.status_code, code, code.replace("_", " ").title(), str(exc.detail)
        )

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, exc: Exception) -> JSONResponse:
        _log.error("unhandled_exception", error=type(exc).__name__, exc_info=exc)
        return _problem(
            request, 500, "internal_error", "Internal Error", "An unexpected error occurred."
        )
