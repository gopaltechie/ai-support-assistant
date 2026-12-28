from __future__ import annotations

import dataclasses
import json
from collections.abc import Iterator
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from support_assistant.agent.chat import ChatEvent, ConversationStarted, EscalationEvent
from support_assistant.agent.orchestrator import (
    FinalEvent,
    ResetEvent,
    StatusEvent,
    TokenEvent,
)
from support_assistant.domain.errors import UpstreamUnavailable
from support_assistant.entrypoints.http.deps import ContainerDep
from support_assistant.entrypoints.http.security import (
    OptionalPrincipal,
    enforce_chat_rate_limit,
)

router = APIRouter(prefix="/v1", tags=["chat"])


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    conversation_id: UUID | None = None


class CitationOut(BaseModel):
    index: int
    document_title: str
    source_path: str
    location: str
    snippet: str


class EscalationOut(BaseModel):
    handoff_id: UUID
    reason: str
    needs_contact: bool
    expected_response: str


class ChatResponse(BaseModel):
    conversation_id: UUID
    escalation: EscalationOut | None = None
    answer: str
    citations: list[CitationOut]
    grounded: bool
    abstained: bool
    failed: bool


class MessageOut(BaseModel):
    id: UUID
    role: str
    content: str
    citations: list[dict[str, Any]]
    created_at: str


def _wire(event: ChatEvent) -> tuple[str, dict[str, Any]] | None:
    match event:
        case ConversationStarted(conversation_id=cid):
            return "conversation", {"conversation_id": str(cid)}
        case EscalationEvent() as e:
            return "escalation", {
                "handoff_id": str(e.handoff_id),
                "reason": e.reason,
                "needs_contact": e.needs_contact,
                "expected_response": e.expected_response,
            }
        case StatusEvent(text=text):
            return "status", {"text": text}
        case TokenEvent(text=text):
            return "token", {"text": text}
        case ResetEvent():
            return "reset", {}
        case FinalEvent(result=result):
            return "final", {
                "answer": result.text,
                "citations": [dataclasses.asdict(c) for c in result.citations],
                "grounded": result.grounded,
                "abstained": result.abstained,
                "failed": result.failed,
            }
    return None


def _sse(events: Iterator[ChatEvent]) -> Iterator[str]:
    try:
        for event in events:
            if (wire := _wire(event)) is not None:
                name, data = wire
                yield f"event: {name}\ndata: {json.dumps(data)}\n\n"
    except UpstreamUnavailable:
        yield 'event: error\ndata: {"code": "upstream_unavailable"}\n\n'


@router.post("/chat", response_model=ChatResponse, dependencies=[Depends(enforce_chat_rate_limit)])
def chat(
    body: ChatRequest, request: Request, container: ContainerDep, principal: OptionalPrincipal
) -> ChatResponse:
    conversation_id: UUID | None = body.conversation_id
    final: FinalEvent | None = None
    escalation: EscalationEvent | None = None
    for event in container.chat.send(
        principal, body.conversation_id, body.message, request_id=_request_id(request)
    ):
        if isinstance(event, ConversationStarted):
            conversation_id = event.conversation_id
        elif isinstance(event, EscalationEvent):
            escalation = event
        elif isinstance(event, FinalEvent):
            final = event
    if final is None or conversation_id is None:
        raise UpstreamUnavailable("The assistant did not produce an answer.")
    result = final.result
    return ChatResponse(
        conversation_id=conversation_id,
        escalation=(
            EscalationOut(
                handoff_id=escalation.handoff_id,
                reason=escalation.reason,
                needs_contact=escalation.needs_contact,
                expected_response=escalation.expected_response,
            )
            if escalation
            else None
        ),
        answer=result.text,
        citations=[CitationOut(**dataclasses.asdict(c)) for c in result.citations],
        grounded=result.grounded,
        abstained=result.abstained,
        failed=result.failed,
    )


@router.post("/chat/stream", dependencies=[Depends(enforce_chat_rate_limit)])
def chat_stream(
    body: ChatRequest, request: Request, container: ContainerDep, principal: OptionalPrincipal
) -> StreamingResponse:
    # send() validates and authorises before returning, so errors become proper HTTP statuses
    # rather than a half-open stream.
    events = container.chat.send(
        principal, body.conversation_id, body.message, request_id=_request_id(request)
    )
    return StreamingResponse(
        _sse(events),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.get("/conversations/{conversation_id}/messages", response_model=list[MessageOut])
def messages(
    conversation_id: UUID, container: ContainerDep, principal: OptionalPrincipal
) -> list[MessageOut]:
    return [
        MessageOut(
            id=m.id,
            role=m.role,
            content=m.content,
            citations=list(m.citations),
            created_at=m.created_at.isoformat(),
        )
        for m in container.chat.history(principal, conversation_id)
    ]


def _request_id(request: Request) -> str:
    value = getattr(request.state, "request_id", None)
    return value if isinstance(value, str) else "-"
