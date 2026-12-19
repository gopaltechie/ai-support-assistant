"""The human side: work the queue, read context, claim, resolve, rate AI answers."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from support_assistant.application.ports.accounts import ConversationRepository
from support_assistant.application.ports.clock import Clock
from support_assistant.application.ports.crm import AuditLog
from support_assistant.application.ports.escalation import HandoffRepository
from support_assistant.domain.accounts import Principal, Role, StoredMessage
from support_assistant.domain.crm import AuditEvent
from support_assistant.domain.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from support_assistant.domain.escalation import AnswerFeedback, Handoff, HandoffStatus

MAX_NOTE = 1000


@dataclass(frozen=True, slots=True)
class HandoffDetail:
    handoff: Handoff
    transcript: list[StoredMessage]


def feedback_rows(
    handoffs: HandoffRepository, conversations: ConversationRepository, limit: int
) -> list[dict[str, str]]:
    """Question, answer and verdict per rated answer, for review before any enters a dataset.

    Rows can contain customer text: review and redact them before promoting a case.
    """
    rows: list[dict[str, str]] = []
    for feedback in handoffs.list_feedback(limit):
        answer = conversations.get_message(feedback.message_id)
        if answer is None:
            continue
        history = conversations.recent(answer.conversation_id, 200, include_shadow=True)
        before = [m for m in history if m.created_at <= answer.created_at and m.role == "user"]
        rows.append(
            {
                "question": before[-1].content if before else "",
                "answer": answer.content,
                "kind": "draft" if answer.is_shadow else "answer",
                "rating": feedback.rating,
                "note": feedback.note,
            }
        )
    return rows


class HandoffDesk:
    def __init__(
        self,
        handoffs: HandoffRepository,
        conversations: ConversationRepository,
        audit: AuditLog,
        clock: Clock,
    ) -> None:
        self._handoffs = handoffs
        self._conversations = conversations
        self._audit = audit
        self._clock = clock

    def queue(
        self, agent: Principal, status: HandoffStatus | None, limit: int = 50
    ) -> list[Handoff]:
        self._require_staff(agent)
        return self._handoffs.list_queue(status, max(1, min(limit, 200)))

    def detail(self, agent: Principal, handoff_id: UUID) -> HandoffDetail:
        self._require_staff(agent)
        handoff = self._get(handoff_id)
        # Reading a customer's conversation is a data access like any other: it is audited.
        self._record(agent, handoff, "handoff.read")
        transcript = self._conversations.recent(handoff.conversation_id, 200, include_shadow=True)
        return HandoffDetail(handoff, transcript)

    def claim(self, agent: Principal, handoff_id: UUID) -> Handoff:
        self._require_staff(agent)
        handoff = self._get(handoff_id)
        claimed = self._handoffs.claim(handoff_id, agent.user_id, self._clock.now())
        if claimed is None:
            raise Conflict("This handoff has already been taken.")
        self._record(agent, handoff, "handoff.claim")
        return claimed

    def resolve(self, agent: Principal, handoff_id: UUID, note: str) -> Handoff:
        self._require_staff(agent)
        text = note.strip()
        if not text:
            raise ValidationFailed("A resolution note is required.")
        if len(text) > MAX_NOTE:
            raise ValidationFailed(f"The note is too long (limit {MAX_NOTE} characters).")
        handoff = self._get(handoff_id)
        resolved = self._handoffs.resolve(handoff_id, agent.user_id, text, self._clock.now())
        if resolved is None:
            raise Conflict("Only the agent who claimed this handoff can resolve it.")
        self._record(agent, handoff, "handoff.resolve")
        return resolved

    def rate_answer(self, agent: Principal, message_id: UUID, rating: str, note: str) -> None:
        self._require_staff(agent)
        if rating not in ("up", "down"):
            raise ValidationFailed("Rating must be 'up' or 'down'.")
        message = self._conversations.get_message(message_id)
        if message is None or message.role != "assistant":
            raise NotFound("Answer not found.")
        self._handoffs.add_feedback(
            AnswerFeedback(message_id, agent.user_id, rating, note.strip()[:500], self._clock.now())
        )

    def export_feedback(self, admin: Principal, limit: int = 1000) -> list[dict[str, str]]:
        """Question/answer/verdict rows to review and promote into the evaluation datasets."""
        if admin.role is not Role.ADMIN:
            raise PermissionDenied("Only administrators can export feedback.")
        return feedback_rows(self._handoffs, self._conversations, limit)

    # ------------------------------------------------------------------------- internals
    @staticmethod
    def _require_staff(principal: Principal) -> None:
        if principal.role not in (Role.AGENT, Role.ADMIN):
            raise PermissionDenied("Agent access required.")

    def _get(self, handoff_id: UUID) -> Handoff:
        handoff = self._handoffs.get(handoff_id)
        if handoff is None:
            raise NotFound("Handoff not found.")
        return handoff

    def _record(self, agent: Principal, handoff: Handoff, action: str) -> None:
        self._audit.record(
            AuditEvent(
                occurred_at=self._clock.now(),
                actor_user_id=str(agent.user_id),
                customer_id=handoff.customer_id or "anonymous",
                action=action,
                resource=str(handoff.id),
                outcome="ok",
                request_id="-",
                conversation_id=str(handoff.conversation_id),
            )
        )
