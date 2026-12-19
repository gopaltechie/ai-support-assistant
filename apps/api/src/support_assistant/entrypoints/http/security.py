"""Web-session plumbing: cookie handling, principal resolution, role checks, rate limits."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request, Response

from support_assistant.application.ports.accounts import RateDecision
from support_assistant.config import Settings
from support_assistant.domain.accounts import Principal, Role
from support_assistant.domain.errors import AuthenticationFailed, PermissionDenied, RateLimited
from support_assistant.entrypoints.http.deps import ContainerDep


def client_ip(request: Request) -> str:
    # Behind a proxy this needs a trusted-proxy allowlist; see docs/architecture.md.
    return request.client.host if request.client else "unknown"


def set_session_cookie(response: Response, settings: Settings, token: str) -> None:
    response.set_cookie(
        settings.session_cookie_name,
        token,
        max_age=settings.session_lifetime_hours * 3600,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
        path="/",
    )


def clear_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        settings.session_cookie_name,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
        path="/",
    )


def optional_principal(request: Request, container: ContainerDep) -> Principal | None:
    token = request.cookies.get(container.settings.session_cookie_name)
    return container.auth.authenticate(token)


def required_principal(
    principal: Annotated[Principal | None, Depends(optional_principal)],
) -> Principal:
    if principal is None:
        raise AuthenticationFailed("Sign in to continue.")
    return principal


def require_role(*roles: Role):  # type: ignore[no-untyped-def]
    def check(principal: Annotated[Principal, Depends(required_principal)]) -> Principal:
        if principal.role not in roles:
            raise PermissionDenied("You do not have access to this resource.")
        return principal

    return check


def enforce_chat_rate_limit(
    request: Request,
    container: ContainerDep,
    principal: Annotated[Principal | None, Depends(optional_principal)],
) -> None:
    key = f"chat:user:{principal.user_id}" if principal else f"chat:ip:{client_ip(request)}"
    decision: RateDecision = container.limiter.hit(
        key, limit=container.settings.chat_rate_limit_per_minute, window_seconds=60
    )
    if not decision.allowed:
        raise RateLimited("You are sending messages too quickly. Please slow down.")


OptionalPrincipal = Annotated[Principal | None, Depends(optional_principal)]
CurrentPrincipal = Annotated[Principal, Depends(required_principal)]
AdminPrincipal = Annotated[Principal, Depends(require_role(Role.ADMIN))]
