"""The agent desk: queue, context, claim, resolve and rating AI answers."""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from support_assistant.domain.escalation import Handoff, HandoffStatus
from support_assistant.entrypoints.http.deps import ContainerDep
from support_assistant.entrypoints.http.security import AdminPrincipal, CurrentPrincipal

router = APIRouter(prefix="/v1/agent", tags=["agent"])


class HandoffOut(BaseModel):
    id: UUID
    conversation_id: UUID
    reason: str
    priority: str
    status: str
    intent: str
    summary: str
    tried: list[str]
    sources: list[str]
    created_at: str
    customer_id: str | None
    contact_email: str | None
    needs_contact: bool
    claimed_by: UUID | None
    resolution_note: str | None

    @classmethod
    def of(cls, h: Handoff) -> HandoffOut:
        return cls(
            id=h.id,
            conversation_id=h.conversation_id,
            reason=h.reason.value,
            priority=h.priority.value,
            status=h.status.value,
            intent=h.intent,
            summary=h.summary,
            tried=list(h.tried),
            sources=list(h.sources),
            created_at=h.created_at.isoformat(),
            customer_id=h.customer_id,
            contact_email=h.contact_email,
            needs_contact=h.needs_contact,
            claimed_by=h.claimed_by,
            resolution_note=h.resolution_note,
        )


class TranscriptMessage(BaseModel):
    id: UUID
    role: str
    content: str
    citations: list[dict[str, Any]]
    created_at: str
    shadow: bool = False  # an AI draft that was never shown to the customer


class HandoffDetailOut(BaseModel):
    handoff: HandoffOut
    transcript: list[TranscriptMessage]


class ResolveRequest(BaseModel):
    note: str = Field(min_length=1, max_length=1000)


class FeedbackRequest(BaseModel):
    rating: str = Field(pattern="^(up|down)$")
    note: str = Field(default="", max_length=500)


@router.get("/handoffs", response_model=list[HandoffOut])
def queue(
    container: ContainerDep,
    principal: CurrentPrincipal,
    status: Annotated[HandoffStatus | None, Query()] = HandoffStatus.OPEN,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[HandoffOut]:
    return [HandoffOut.of(h) for h in container.desk.queue(principal, status, limit)]


@router.get("/handoffs/{handoff_id}", response_model=HandoffDetailOut)
def detail(
    handoff_id: UUID, container: ContainerDep, principal: CurrentPrincipal
) -> HandoffDetailOut:
    result = container.desk.detail(principal, handoff_id)
    return HandoffDetailOut(
        handoff=HandoffOut.of(result.handoff),
        transcript=[
            TranscriptMessage(
                id=m.id,
                role=m.role,
                content=m.content,
                citations=list(m.citations),
                created_at=m.created_at.isoformat(),
                shadow=m.is_shadow,
            )
            for m in result.transcript
        ],
    )


@router.post("/handoffs/{handoff_id}/claim", response_model=HandoffOut)
def claim(handoff_id: UUID, container: ContainerDep, principal: CurrentPrincipal) -> HandoffOut:
    return HandoffOut.of(container.desk.claim(principal, handoff_id))


@router.post("/handoffs/{handoff_id}/resolve", response_model=HandoffOut)
def resolve(
    handoff_id: UUID, body: ResolveRequest, container: ContainerDep, principal: CurrentPrincipal
) -> HandoffOut:
    return HandoffOut.of(container.desk.resolve(principal, handoff_id, body.note))


@router.post("/messages/{message_id}/feedback", status_code=204)
def rate_answer(
    message_id: UUID, body: FeedbackRequest, container: ContainerDep, principal: CurrentPrincipal
) -> None:
    container.desk.rate_answer(principal, message_id, body.rating, body.note)


@router.get("/feedback/export")
def export_feedback(container: ContainerDep, admin: AdminPrincipal) -> list[dict[str, str]]:
    return container.desk.export_feedback(admin)
