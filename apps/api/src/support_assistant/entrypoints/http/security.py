"""Web-session plumbing: cookie handling, principal resolution, role checks, rate limits."""

from __future__ import annotations

import ipaddress
from typing import Annotated

from fastapi import Depends, Request, Response

from support_assistant.application.ports.accounts import RateDecision
from support_assistant.config import Settings
from support_assistant.domain.accounts import Principal, Role
from support_assistant.domain.errors import AuthenticationFailed, PermissionDenied, RateLimited
from support_assistant.entrypoints.http.deps import ContainerDep


def _trusted(peer: str, trusted: list[str]) -> bool:
    try:
        address = ipaddress.ip_address(peer)
    except ValueError:
        return False
    return any(address in ipaddress.ip_network(entry, strict=False) for entry in trusted)


def resolve_client_ip(peer: str | None, forwarded: str | None, trusted: list[str]) -> str:
    """The caller's address. X-Forwarded-For is honoured only when the direct peer is a trusted
    proxy, and then read right to left, skipping further trusted hops, so a client cannot choose
    the address that rate limits and audit events see."""
    if peer is None:
        return "unknown"
    if not trusted or not _trusted(peer, trusted) or not forwarded:
        return peer
    for candidate in reversed([part.strip() for part in forwarded.split(",") if part.strip()]):
        try:
            ipaddress.ip_address(candidate)
        except ValueError:
            return peer  # malformed header: do not guess
        if not _trusted(candidate, trusted):
            return candidate
    return peer


def client_ip(request: Request) -> str:
    settings: Settings = request.app.state.container.settings
    peer = request.client.host if request.client else None
    return resolve_client_ip(peer, request.headers.get("x-forwarded-for"), settings.trusted_proxies)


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
