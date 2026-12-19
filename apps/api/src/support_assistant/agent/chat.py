"""Chat use case: conversation ownership, history, persistence and the agent run."""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from dataclasses import dataclass
from uuid import UUID, uuid4

from support_assistant.agent.orchestrator import AgentEvent, FinalEvent, Orchestrator
from support_assistant.application.context import RequestContext
from support_assistant.application.ports.accounts import ConversationRepository
from support_assistant.application.ports.clock import Clock
from support_assistant.application.ports.llm import ChatMessage
from support_assistant.domain.accounts import Conversation, Principal, StoredMessage
from support_assistant.domain.errors import NotFound, ValidationFailed


@dataclass(frozen=True, slots=True)
class ChatSettings:
    max_message_chars: int = 2000
    history_messages: int = 12
    max_messages_per_conversation: int = 200


@dataclass(frozen=True, slots=True)
class ConversationStarted:
    conversation_id: UUID


ChatEvent = ConversationStarted | AgentEvent


class ChatService:
    def __init__(
        self,
        conversations: ConversationRepository,
        orchestrator: Orchestrator,
        clock: Clock,
        settings: ChatSettings | None = None,
    ) -> None:
        self._conversations = conversations
        self._orchestrator = orchestrator
        self._clock = clock
        self._settings = settings or ChatSettings()

    def send(
        self,
        principal: Principal | None,
        conversation_id: UUID | None,
        text: str,
        *,
        request_id: str = "-",
    ) -> Iterator[ChatEvent]:
        cfg = self._settings
        message = text.strip()
        if not message:
            raise ValidationFailed("Message must not be empty.")
        if len(message) > cfg.max_message_chars:
            raise ValidationFailed(
                f"Message is too long (limit {cfg.max_message_chars} characters)."
            )

        owner = principal.user_id if principal else None
        conversation = self._resolve(owner, conversation_id)
        if self._conversations.count(conversation.id) >= cfg.max_messages_per_conversation:
            raise ValidationFailed("This conversation is too long. Please start a new one.")

        history = [
            ChatMessage("user" if m.role == "user" else "assistant", m.content)
            for m in self._conversations.recent(conversation.id, cfg.history_messages)
        ]
        self._append(conversation.id, "user", message)
        return self._run(principal, conversation, history, message, request_id)

    def history(self, principal: Principal | None, conversation_id: UUID) -> list[StoredMessage]:
        conversation = self._resolve(principal.user_id if principal else None, conversation_id)
        return self._conversations.recent(
            conversation.id, self._settings.max_messages_per_conversation
        )

    # --------------------------------------------------------------------------- internals
    def _resolve(self, owner: UUID | None, conversation_id: UUID | None) -> Conversation:
        if conversation_id is None:
            return self._conversations.create(owner, self._clock.now())
        conversation = self._conversations.get(conversation_id)
        # Not-owned and non-existent are indistinguishable to the caller.
        if conversation is None or conversation.owner_user_id != owner:
            raise NotFound("Conversation not found.")
        return conversation

    def _run(
        self,
        principal: Principal | None,
        conversation: Conversation,
        history: list[ChatMessage],
        message: str,
        request_id: str,
    ) -> Iterator[ChatEvent]:
        ctx = RequestContext(
            request_id=request_id,
            customer=principal.customer if principal else None,
            conversation_id=str(conversation.id),
        )
        yield ConversationStarted(conversation.id)
        for event in self._orchestrator.run(ctx, history, message):
            if isinstance(event, FinalEvent):
                citations = tuple(dataclasses.asdict(c) for c in event.result.citations)
                self._append(conversation.id, "assistant", event.result.text, citations)
            yield event

    def _append(
        self,
        conversation_id: UUID,
        role: str,
        content: str,
        citations: tuple[dict[str, object], ...] = (),
    ) -> None:
        self._conversations.append(
            StoredMessage(uuid4(), conversation_id, role, content, self._clock.now(), citations)
        )
