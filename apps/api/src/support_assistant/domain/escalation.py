"""Escalation to a human agent: reasons, priorities and the handoff record."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID


class HandoffReason(StrEnum):
    USER_REQUESTED = "user_requested"
    SECURITY = "security"
    LEGAL = "legal"
    CHURN_RISK = "churn_risk"
    LARGE_REFUND = "large_refund"
    NEGATIVE_SENTIMENT = "negative_sentiment"
    LOW_CONFIDENCE = "low_confidence"
    SYSTEM_ERROR = "system_error"
    MODEL_REQUESTED = "model_requested"
    ROLLOUT_HOLDBACK = "rollout_holdback"  # outside the assistant's current traffic share


class Priority(StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"

    @property
    def rank(self) -> int:
        return ("low", "normal", "high", "urgent").index(self.value)


# What a human should look at first. Security outranks everything.
DEFAULT_PRIORITY: dict[HandoffReason, Priority] = {
    HandoffReason.SECURITY: Priority.URGENT,
    HandoffReason.LEGAL: Priority.HIGH,
    HandoffReason.CHURN_RISK: Priority.HIGH,
    HandoffReason.LARGE_REFUND: Priority.HIGH,
    HandoffReason.NEGATIVE_SENTIMENT: Priority.HIGH,
    HandoffReason.USER_REQUESTED: Priority.NORMAL,
    HandoffReason.LOW_CONFIDENCE: Priority.NORMAL,
    HandoffReason.SYSTEM_ERROR: Priority.NORMAL,
    HandoffReason.MODEL_REQUESTED: Priority.NORMAL,
    HandoffReason.ROLLOUT_HOLDBACK: Priority.NORMAL,
}


class HandoffStatus(StrEnum):
    OPEN = "open"
    CLAIMED = "claimed"
    RESOLVED = "resolved"


@dataclass(frozen=True, slots=True)
class Handoff:
    id: UUID
    conversation_id: UUID
    reason: HandoffReason
    priority: Priority
    status: HandoffStatus
    intent: str
    summary: str
    tried: tuple[str, ...]
    sources: tuple[str, ...]
    created_at: datetime
    requester_user_id: UUID | None = None
    customer_id: str | None = None
    contact_email: str | None = None
    claimed_by: UUID | None = None
    claimed_at: datetime | None = None
    resolved_at: datetime | None = None
    resolution_note: str | None = None

    @property
    def needs_contact(self) -> bool:
        """An anonymous visitor with no email cannot be reached after the chat ends."""
        return self.requester_user_id is None and not self.contact_email


@dataclass(frozen=True, slots=True)
class AnswerFeedback:
    """An agent's verdict on one AI answer; exported to grow the evaluation sets."""

    message_id: UUID
    agent_user_id: UUID
    rating: str  # "up" | "down"
    note: str
    created_at: datetime
