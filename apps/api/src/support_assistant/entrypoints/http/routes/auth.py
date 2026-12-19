from __future__ import annotations

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from support_assistant.domain.accounts import Principal
from support_assistant.entrypoints.http.deps import ContainerDep
from support_assistant.entrypoints.http.security import (
    OptionalPrincipal,
    clear_session_cookie,
    client_ip,
    set_session_cookie,
)

router = APIRouter(prefix="/v1/auth", tags=["auth"])


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class UserOut(BaseModel):
    username: str
    display_name: str
    role: str
    verified_customer: bool

    @classmethod
    def of(cls, principal: Principal) -> UserOut:
        return cls(
            username=principal.username,
            display_name=principal.display_name,
            role=principal.role.value,
            verified_customer=principal.customer is not None,
        )


@router.post("/login", response_model=UserOut)
def login(
    body: LoginRequest, request: Request, response: Response, container: ContainerDep
) -> UserOut:
    result = container.auth.login(body.username, body.password, client_ip(request))
    set_session_cookie(response, container.settings, result.token)
    return UserOut.of(result.principal)


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, container: ContainerDep) -> None:
    container.auth.logout(request.cookies.get(container.settings.session_cookie_name))
    clear_session_cookie(response, container.settings)


@router.get("/me", response_model=UserOut | None)
def me(principal: OptionalPrincipal) -> UserOut | None:
    """The current user, or null for an anonymous visitor (not an error: the chat is public)."""
    return UserOut.of(principal) if principal else None
