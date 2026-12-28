"""Chat use case: conversation ownership, history, escalation policy and the agent run."""

from __future__ import annotations

import dataclasses
import time
from collections.abc import Iterator
from dataclasses import dataclass
from uuid import UUID, uuid4

from support_assistant.agent.orchestrator import (
    AgentEvent,
    AgentResult,
    FinalEvent,
    Orchestrator,
    TokenEvent,
)
from support_assistant.application.context import RequestContext
from support_assistant.application.escalation import EscalationService
from support_assistant.application.escalation_policy import (
    HUMAN_OFFER_MARKER,
    PolicyDecision,
    check_message,
    check_outcome,
)
from support_assistant.application.guardrails import injection_signals, sanitize_input
from support_assistant.application.ports.accounts import ConversationRepository
from support_assistant.application.ports.clock import Clock
from support_assistant.application.ports.llm import ChatMessage, Usage
from support_assistant.application.ports.telemetry import NullTelemetry, Telemetry
from support_assistant.application.rollout import in_rollout
from support_assistant.domain.accounts import Conversation, Principal, StoredMessage
from support_assistant.domain.errors import NotFound, ValidationFailed
from support_assistant.domain.escalation import DEFAULT_PRIORITY, Handoff, HandoffReason
from support_assistant.observability.logging import get_logger

_log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class ChatSettings:
    max_message_chars: int = 2000
    history_messages: int = 12
    max_messages_per_conversation: int = 200
    refund_threshold_cents: int = 20_000
    rollout_percent: int = 100  # share of new conversations the assistant answers
    shadow_drafts: bool = True  # held-back conversations still get a private AI draft for staff


@dataclass(frozen=True, slots=True)
class ConversationStarted:
    conversation_id: UUID


@dataclass(frozen=True, slots=True)
class EscalationEvent:
    """A human has been asked to take over: clients show a banner, maybe a contact form."""

    handoff_id: UUID
    reason: str
    needs_contact: bool
    expected_response: str


ChatEvent = ConversationStarted | EscalationEvent | AgentEvent

_LEAD_INS: dict[HandoffReason, str] = {
    HandoffReason.SECURITY: (
        "I'm sorry this happened. Because it may involve your account's security, I've marked it "
        "urgent for our team. For your protection I can't change anything on your account in chat."
    ),
    HandoffReason.LEGAL: (
        "Thanks for explaining. Matters like this need a person, so I've passed your conversation "
        "to our team."
    ),
    HandoffReason.CHURN_RISK: (
        "I'm sorry to hear that. Account changes like this are handled by a person, so I've "
        "passed your conversation to our team."
    ),
    HandoffReason.LARGE_REFUND: (
        "Refunds of this size need a person to review them, so I've passed your conversation "
        "to our team."
    ),
    HandoffReason.NEGATIVE_SENTIMENT: (
        "I'm sorry this has been frustrating. I've passed your conversation to a human agent who "
        "can look into it properly."
    ),
    HandoffReason.USER_REQUESTED: "Of course. I've asked a human agent to take over.",
    HandoffReason.ROLLOUT_HOLDBACK: (
        "Thanks for getting in touch. A member of our team will take it from here."
    ),
}
_NOTICES: dict[HandoffReason, str] = {
    HandoffReason.LOW_CONFIDENCE: (
        "I still can't find a reliable answer, so I've passed this to a human agent."
    ),
    HandoffReason.SYSTEM_ERROR: (
        "I'm having trouble right now, so I've passed this to a human agent."
    ),
}


class ChatService:
    def __init__(
        self,
        conversations: ConversationRepository,
        orchestrator: Orchestrator,
        escalation: EscalationService,
        clock: Clock,
        settings: ChatSettings | None = None,
        telemetry: Telemetry | None = None,
    ) -> None:
        self._telemetry: Telemetry = telemetry or NullTelemetry()
        self._conversations = conversations
        self._orchestrator = orchestrator
        self._escalation = escalation
        self._clock = clock
        self._settings = settings or ChatSettings()

    # ------------------------------------------------------------------------------ chat
    def send(
        self,
        principal: Principal | None,
        conversation_id: UUID | None,
        text: str,
        *,
        request_id: str = "-",
    ) -> Iterator[ChatEvent]:
        cfg = self._settings
        message = sanitize_input(text)
        if not message:
            raise ValidationFailed("Message must not be empty.")
        if len(message) > cfg.max_message_chars:
            raise ValidationFailed(
                f"Message is too long (limit {cfg.max_message_chars} characters)."
            )

        conversation = self._resolve(principal.user_id if principal else None, conversation_id)
        if self._conversations.count(conversation.id) >= cfg.max_messages_per_conversation:
            raise ValidationFailed("This conversation is too long. Please start a new one.")

        stored = self._conversations.recent(conversation.id, cfg.history_messages)
        history = [ChatMessage(m.role, m.content) for m in stored]  # type: ignore[arg-type]
        last_assistant = next((m for m in reversed(stored) if m.role == "assistant"), None)
        offered_human = bool(
            last_assistant and HUMAN_OFFER_MARKER in last_assistant.content.lower()
        )
        decision = check_message(
            message,
            offered_human=offered_human,
            refund_threshold_cents=cfg.refund_threshold_cents,
        )
        held_back = decision is None and not in_rollout(conversation.id, cfg.rollout_percent)
        if held_back:
            decision = PolicyDecision(
                HandoffReason.ROLLOUT_HOLDBACK, DEFAULT_PRIORITY[HandoffReason.ROLLOUT_HOLDBACK]
            )
        for signal in injection_signals(message):
            # Observed, never blocked: heuristics misfire, and the real defences are structural.
            self._telemetry.guardrail(f"injection_{signal}")
            _log.warning("injection_signal", signal=signal, conversation_id=str(conversation.id))
        self._append(conversation.id, "user", message)
        previous_abstained = bool(last_assistant and last_assistant.meta.get("abstained"))
        return self._run(
            principal,
            conversation,
            history,
            message,
            request_id,
            decision,
            previous_abstained,
            held_back,
        )

    def history(self, principal: Principal | None, conversation_id: UUID) -> list[StoredMessage]:
        conversation = self._resolve(principal.user_id if principal else None, conversation_id)
        limit = self._settings.max_messages_per_conversation
        return self._conversations.recent(conversation.id, limit)

    # ------------------------------------------------------------------ explicit handoffs
    def request_human(
        self,
        principal: Principal | None,
        conversation_id: UUID,
        *,
        note: str | None = None,
        contact_email: str | None = None,
    ) -> tuple[Handoff, bool]:
        """The "talk to a human" button: no model, no policy, just a handoff."""
        conversation = self._resolve(principal.user_id if principal else None, conversation_id)
        return self._escalation.escalate(
            conversation.id,
            HandoffReason.USER_REQUESTED,
            requester_user_id=principal.user_id if principal else None,
            customer_id=principal.customer.customer_id
            if principal and principal.customer
            else None,
            contact_email=contact_email,
            note=note,
        )

    def handoff_for(self, principal: Principal | None, conversation_id: UUID) -> Handoff | None:
        conversation = self._resolve(principal.user_id if principal else None, conversation_id)
        return self._escalation.active_handoff(conversation.id)

    def leave_contact(
        self, principal: Principal | None, conversation_id: UUID, email: str
    ) -> Handoff:
        conversation = self._resolve(principal.user_id if principal else None, conversation_id)
        return self._escalation.set_contact(conversation.id, email)

    def expected_response(self) -> str:
        return self._escalation.expected_response()

    # --------------------------------------------------------------------------- internals
    def _resolve(self, owner: UUID | None, conversation_id: UUID | None) -> Conversation:
        if conversation_id is None:
            return self._conversations.create(owner, self._clock.now())
        conversation = self._conversations.get(conversation_id)
        # Not-owned and non-existent are indistinguishable to the caller.
        if conversation is None or conversation.owner_user_id != owner:
            raise NotFound("Conversation not found.")
        return conversation

    def _escalate(
        self,
        principal: Principal | None,
        conversation: Conversation,
        decision: PolicyDecision,
    ) -> tuple[Handoff, bool]:
        handoff, created = self._escalation.escalate(
            conversation.id,
            decision.reason,
            priority=decision.priority,
            requester_user_id=principal.user_id if principal else None,
            customer_id=principal.customer.customer_id
            if principal and principal.customer
            else None,
        )
        if created:
            self._telemetry.escalation(decision.reason.value)
        return handoff, created

    def _handoff_text(self, decision: PolicyDecision, handoff: Handoff, created: bool) -> str:
        expected = self._escalation.expected_response()
        if not created:
            return f"A human agent already has this conversation. {expected}"
        lead = _LEAD_INS.get(decision.reason, "I've asked a human agent to take over.")
        contact = (
            " Please leave an email address below so they can reach you."
            if handoff.needs_contact
            else ""
        )
        seen = "They can see this conversation, so you won't need to repeat yourself."
        return f"{lead} {expected} {seen}{contact}"

    def _run(
        self,
        principal: Principal | None,
        conversation: Conversation,
        history: list[ChatMessage],
        message: str,
        request_id: str,
        decision: PolicyDecision | None,
        previous_abstained: bool,
        held_back: bool = False,
    ) -> Iterator[ChatEvent]:
        ctx = RequestContext(
            request_id=request_id,
            customer=principal.customer if principal else None,
            conversation_id=str(conversation.id),
        )
        started = time.perf_counter()
        yield ConversationStarted(conversation.id)

        if decision is not None:
            # High-stakes topics never reach the model: a fixed, reviewed response and a handoff.
            handoff, created = self._escalate(principal, conversation, decision)
            reply = self._handoff_text(decision, handoff, created)
            yield self._event(handoff)
            yield TokenEvent(reply)
            result = AgentResult(
                text=reply,
                citations=(),
                usage=Usage(),
                trace=(),
                tools_used=("escalate",),
                grounded=False,
                abstained=False,
            )
            self._append(conversation.id, "assistant", reply, (), self._meta(result, handoff))
            label = "held_back" if held_back else "escalated_policy"
            self._telemetry.turn(label, time.perf_counter() - started, 0, 0)
            yield FinalEvent(result)
            if held_back and self._settings.shadow_drafts:
                # After the customer has their reply: a private draft for the agent who picks it up.
                self._write_draft(ctx, conversation, history, message)
            return

        for event in self._orchestrator.run(ctx, history, message):
            if not isinstance(event, FinalEvent):
                yield event
                continue
            result = event.result
            active = self._escalation.active_handoff(conversation.id)
            outcome = check_outcome(
                abstained=result.abstained,
                failed=result.failed,
                previous_abstained=previous_abstained,
            )
            if outcome is not None and active is None:
                active, created = self._escalate(principal, conversation, outcome)
                if created:
                    notice = self._notice(outcome, active)
                    result = dataclasses.replace(result, text=f"{result.text}\n\n{notice}".strip())
                    yield TokenEvent(f"\n\n{notice}")
            self._record_turn(result, outcome, started)
            if active is not None:
                yield self._event(active)
            citations = tuple(dataclasses.asdict(c) for c in result.citations)
            self._append(
                conversation.id, "assistant", result.text, citations, self._meta(result, active)
            )
            yield FinalEvent(result)

    def _record_turn(
        self, result: AgentResult, outcome: PolicyDecision | None, started: float
    ) -> None:
        label = (
            "failed"
            if result.failed
            else "escalated_outcome"
            if outcome is not None
            else "abstained"
            if result.abstained
            else "answered"
        )
        telemetry = self._telemetry
        telemetry.turn(
            label,
            time.perf_counter() - started,
            result.usage.input_tokens,
            result.usage.output_tokens,
        )
        for step in result.trace:
            if step.kind == "tool":
                telemetry.tool(step.name, step.ok)
        for kind in result.redactions:
            telemetry.guardrail(f"redacted_{kind}")

    def _write_draft(
        self,
        ctx: RequestContext,
        conversation: Conversation,
        history: list[ChatMessage],
        message: str,
    ) -> None:
        """Run the assistant on a conversation it is not serving and keep the result for staff.

        The customer never sees it and it never feeds back into the conversation's history. Any
        failure is swallowed: a draft is a convenience, not part of the customer's request.
        """
        customer_turns = [m for m in history if m.role == "user"]  # not our own hand-off notices
        result: AgentResult | None = None
        try:
            for event in self._orchestrator.run(ctx, customer_turns, message):
                if isinstance(event, FinalEvent):
                    result = event.result
        except Exception as error:
            _log.warning("shadow_draft_failed", error=type(error).__name__)
            return
        if result is None or result.failed:
            return
        meta = self._meta(result, None)
        meta["shadow"] = True
        citations = tuple(dataclasses.asdict(c) for c in result.citations)
        self._append(conversation.id, "assistant", result.text, citations, meta)
        self._telemetry.guardrail("shadow_draft")
        for kind in result.redactions:
            self._telemetry.guardrail(f"redacted_{kind}")

    def _notice(self, decision: PolicyDecision, handoff: Handoff) -> str:
        lead = _NOTICES.get(decision.reason, "I've passed this to a human agent.")
        contact = (
            " Please leave an email address below so they can reach you."
            if handoff.needs_contact
            else ""
        )
        return f"{lead} {self._escalation.expected_response()}{contact}"

    def _event(self, handoff: Handoff) -> EscalationEvent:
        return EscalationEvent(
            handoff.id,
            handoff.reason.value,
            handoff.needs_contact,
            self._escalation.expected_response(),
        )

    @staticmethod
    def _meta(result: AgentResult, handoff: Handoff | None) -> dict[str, object]:
        meta: dict[str, object] = {
            "tools": list(result.tools_used),
            "abstained": result.abstained,
            "failed": result.failed,
        }
        if handoff is not None:
            meta["handoff_id"] = str(handoff.id)
        return meta

    def _append(
        self,
        conversation_id: UUID,
        role: str,
        content: str,
        citations: tuple[dict[str, object], ...] = (),
        meta: dict[str, object] | None = None,
    ) -> None:
        self._conversations.append(
            StoredMessage(
                uuid4(), conversation_id, role, content, self._clock.now(), citations, meta or {}
            )
        )
