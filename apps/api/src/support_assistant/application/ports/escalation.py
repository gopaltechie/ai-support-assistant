"""Ports for handoff records and agent feedback."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol
from uuid import UUID

from support_assistant.domain.escalation import AnswerFeedback, Handoff, HandoffStatus


class HandoffRepository(Protocol):
    def create(self, handoff: Handoff) -> None: ...

    def get(self, handoff_id: UUID) -> Handoff | None: ...

    def get_active_for_conversation(self, conversation_id: UUID) -> Handoff | None:
        """The open or claimed handoff for a conversation, if any."""
        ...

    def list_queue(self, status: HandoffStatus | None, limit: int) -> list[Handoff]:
        """Most urgent first, then oldest first."""
        ...

    def claim(self, handoff_id: UUID, agent_id: UUID, now: datetime) -> Handoff | None:
        """Atomically take an open handoff. None when it was not open (someone else got it)."""
        ...

    def resolve(self, handoff_id: UUID, agent_id: UUID, note: str, now: datetime) -> Handoff | None:
        """Resolve a claimed handoff held by `agent_id`. None when that precondition fails."""
        ...

    def set_contact(self, handoff_id: UUID, email: str) -> Handoff | None: ...

    def add_feedback(self, feedback: AnswerFeedback) -> None:
        """One verdict per (message, agent); a new one replaces the old."""
        ...

    def list_feedback(self, limit: int) -> list[AnswerFeedback]: ...
