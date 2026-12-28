"""Escalation use case: build a handoff a human can act on without re-asking the customer."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from support_assistant.application.ports.accounts import ConversationRepository, RateLimiter
from support_assistant.application.ports.clock import Clock
from support_assistant.application.ports.escalation import HandoffRepository
from support_assistant.domain.accounts import StoredMessage
from support_assistant.domain.errors import RateLimited, ValidationFailed
from support_assistant.domain.escalation import (
    DEFAULT_PRIORITY,
    Handoff,
    HandoffReason,
    HandoffStatus,
    Priority,
)

_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[A-Za-z]{2,24}$")
_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

_INTENTS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("security", re.compile(r"hack|fraud|unauthori|stolen|breach|compromis", re.I)),
    ("returns_refunds", re.compile(r"return|refund|exchange|money back", re.I)),
    ("shipping_delivery", re.compile(r"ship|deliver|track|package|arriv", re.I)),
    ("billing_subscription", re.compile(r"bill|charge|subscript|plan|renew|invoice|cancel", re.I)),
    ("warranty_repair", re.compile(r"warrant|repair|broken|defect|replace", re.I)),
    (
        "technical_support",
        re.compile(r"hub|wifi|wi-fi|pair|setup|set up|offline|light|reset", re.I),
    ),
    ("account", re.compile(r"account|login|password|sign in|profile|points", re.I)),
)


@dataclass(frozen=True, slots=True)
class SupportSchedule:
    """Staffed hours, used to tell the customer when to expect a human."""

    timezone: str = "America/New_York"
    open_hour: int = 8
    close_hour: int = 20
    open_weekdays: tuple[int, ...] = (0, 1, 2, 3, 4)  # Monday = 0

    def _local(self, now: datetime) -> datetime:
        return now.astimezone(ZoneInfo(self.timezone))

    def is_open(self, now: datetime) -> bool:
        local = self._local(now)
        return (
            local.weekday() in self.open_weekdays and self.open_hour <= local.hour < self.close_hour
        )

    def expected_response(self, now: datetime) -> str:
        if self.is_open(now):
            return "A person usually replies within one business hour."
        local = self._local(now)
        day = local
        for _ in range(8):
            candidate = day.replace(hour=self.open_hour, minute=0, second=0, microsecond=0)
            if candidate > local and candidate.weekday() in self.open_weekdays:
                when = (
                    "today"
                    if candidate.date() == local.date()
                    else "tomorrow"
                    if candidate.date() == (local + timedelta(days=1)).date()
                    else _WEEKDAYS[candidate.weekday()]
                )
                hour = candidate.hour % 12 or 12
                suffix = "am" if candidate.hour < 12 else "pm"
                return f"Our team is offline right now and will reply {when} from {hour} {suffix}."
            day = (day + timedelta(days=1)).replace(hour=0, minute=0)
        return "Our team will reply as soon as they are back."


def classify_intent(texts: list[str]) -> str:
    joined = " ".join(texts)
    for name, pattern in _INTENTS:
        if pattern.search(joined):
            return name
    return "general"


def _shorten(text: str, limit: int) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


_TOOL_LABELS = {
    "search_docs": "Searched the documentation",
    "get_my_orders": "Looked up the customer's orders",
    "get_order_status": "Looked up an order",
    "get_my_profile": "Looked up the customer's profile",
    "get_my_subscription": "Looked up the subscription",
    "get_my_tickets": "Looked up support tickets",
}


def build_handoff_summary(
    messages: list[StoredMessage], reason: HandoffReason, *, verified: bool, note: str | None
) -> tuple[str, str, tuple[str, ...], tuple[str, ...]]:
    """Deterministic summary: no model is asked to paraphrase, so nothing can be invented."""
    users = [m for m in messages if m.role == "user"]
    assistants = [m for m in messages if m.role == "assistant"]
    first = users[0].content if users else ""
    last = users[-1].content if users else ""
    intent = classify_intent([m.content for m in users])

    sources: list[str] = []
    for message in assistants:
        for citation in message.citations:
            path = citation.get("source_path")
            if isinstance(path, str) and path not in sources:
                sources.append(path)
    tried: list[str] = []
    for message in assistants:
        for tool in message.meta.get("tools", []):
            label = _TOOL_LABELS.get(tool)
            if label and label not in tried:
                tried.append(label)
    abstentions = sum(1 for m in assistants if m.meta.get("abstained"))
    if abstentions:
        tried.append(f"Could not find an answer {abstentions} time(s)")

    parts = [
        f"{'Signed-in customer' if verified else 'Anonymous visitor'} "
        f"({len(users)} message{'s' if len(users) != 1 else ''}).",
        f"First message: “{_shorten(first, 240)}”",
    ]
    if len(users) > 1:
        parts.append(f"Latest message: “{_shorten(last, 240)}”")
    parts.append(f"Handoff reason: {reason.value.replace('_', ' ')}.")
    if note:
        parts.append(f"Note: {_shorten(note, 300)}")
    return intent, " ".join(parts), tuple(tried), tuple(sources)


class EscalationService:
    def __init__(
        self,
        handoffs: HandoffRepository,
        conversations: ConversationRepository,
        limiter: RateLimiter,
        clock: Clock,
        schedule: SupportSchedule | None = None,
    ) -> None:
        self._handoffs = handoffs
        self._conversations = conversations
        self._limiter = limiter
        self._clock = clock
        self.schedule = schedule or SupportSchedule()

    def expected_response(self) -> str:
        return self.schedule.expected_response(self._clock.now())

    def active_handoff(self, conversation_id: UUID) -> Handoff | None:
        return self._handoffs.get_active_for_conversation(conversation_id)

    def escalate(
        self,
        conversation_id: UUID,
        reason: HandoffReason,
        *,
        requester_user_id: UUID | None,
        customer_id: str | None,
        priority: Priority | None = None,
        contact_email: str | None = None,
        note: str | None = None,
    ) -> tuple[Handoff, bool]:
        """Create a handoff, or return the active one. The bool says whether it is new."""
        existing = self._handoffs.get_active_for_conversation(conversation_id)
        if existing is not None:
            return existing, False
        decision = self._limiter.hit(f"handoff:{conversation_id}", limit=3, window_seconds=3600)
        if not decision.allowed:
            raise RateLimited("This conversation has already been escalated several times.")
        email = self._valid_email(contact_email)
        messages = self._conversations.recent(conversation_id, 50)
        intent, summary, tried, sources = build_handoff_summary(
            messages, reason, verified=customer_id is not None, note=note
        )
        handoff = Handoff(
            id=uuid4(),
            conversation_id=conversation_id,
            reason=reason,
            priority=priority or DEFAULT_PRIORITY[reason],
            status=HandoffStatus.OPEN,
            intent=intent,
            summary=summary,
            tried=tried,
            sources=sources,
            created_at=self._clock.now(),
            requester_user_id=requester_user_id,
            customer_id=customer_id,
            contact_email=email,
        )
        self._handoffs.create(handoff)
        return handoff, True

    def set_contact(self, conversation_id: UUID, email: str) -> Handoff:
        handoff = self._handoffs.get_active_for_conversation(conversation_id)
        if handoff is None:
            raise ValidationFailed("There is no open handoff for this conversation.")
        valid = self._valid_email(email)
        updated = self._handoffs.set_contact(handoff.id, valid or "")
        return updated or handoff

    @staticmethod
    def _valid_email(email: str | None) -> str | None:
        if email is None or not email.strip():
            return None
        cleaned = email.strip()
        if not _EMAIL.match(cleaned):
            raise ValidationFailed("That email address does not look right.")
        return cleaned.lower()
