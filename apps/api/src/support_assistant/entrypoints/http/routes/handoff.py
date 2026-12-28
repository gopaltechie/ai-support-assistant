"""Customer-facing escalation: ask for a human, check status, leave contact details."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from support_assistant.domain.errors import NotFound
from support_assistant.domain.escalation import Handoff
from support_assistant.entrypoints.http.deps import ContainerDep
from support_assistant.entrypoints.http.security import OptionalPrincipal, enforce_chat_rate_limit

router = APIRouter(prefix="/v1/conversations", tags=["handoff"])


class EscalateRequest(BaseModel):
    note: str | None = Field(default=None, max_length=500)
    contact_email: str | None = Field(default=None, max_length=320)


class ContactRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)


class HandoffStatusOut(BaseModel):
    handoff_id: UUID
    status: str
    reason: str
    needs_contact: bool
    expected_response: str
    created: bool = False

    @classmethod
    def of(cls, handoff: Handoff, expected: str, *, created: bool = False) -> HandoffStatusOut:
        return cls(
            handoff_id=handoff.id,
            status=handoff.status.value,
            reason=handoff.reason.value,
            needs_contact=handoff.needs_contact,
            expected_response=expected,
            created=created,
        )


@router.post(
    "/{conversation_id}/escalate",
    response_model=HandoffStatusOut,
    dependencies=[Depends(enforce_chat_rate_limit)],
)
def escalate(
    conversation_id: UUID,
    body: EscalateRequest,
    container: ContainerDep,
    principal: OptionalPrincipal,
) -> HandoffStatusOut:
    handoff, created = container.chat.request_human(
        principal, conversation_id, note=body.note, contact_email=body.contact_email
    )
    return HandoffStatusOut.of(handoff, container.chat.expected_response(), created=created)


@router.get("/{conversation_id}/handoff", response_model=HandoffStatusOut)
def handoff_status(
    conversation_id: UUID, container: ContainerDep, principal: OptionalPrincipal
) -> HandoffStatusOut:
    handoff = container.chat.handoff_for(principal, conversation_id)
    if handoff is None:
        raise NotFound("No active handoff for this conversation.")
    return HandoffStatusOut.of(handoff, container.chat.expected_response())


@router.post("/{conversation_id}/handoff/contact", response_model=HandoffStatusOut)
def leave_contact(
    conversation_id: UUID,
    body: ContactRequest,
    container: ContainerDep,
    principal: OptionalPrincipal,
) -> HandoffStatusOut:
    handoff = container.chat.leave_contact(principal, conversation_id, body.email)
    return HandoffStatusOut.of(handoff, container.chat.expected_response())
