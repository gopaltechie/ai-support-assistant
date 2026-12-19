"""In-memory handoffs and agent feedback."""

from __future__ import annotations

import threading
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from support_assistant.domain.escalation import AnswerFeedback, Handoff, HandoffStatus


class InMemoryHandoffRepository:
    def __init__(self) -> None:
        self._handoffs: dict[UUID, Handoff] = {}
        self._feedback: dict[tuple[UUID, UUID], AnswerFeedback] = {}
        self._lock = threading.Lock()

    def create(self, handoff: Handoff) -> None:
        with self._lock:
            self._handoffs[handoff.id] = handoff

    def get(self, handoff_id: UUID) -> Handoff | None:
        return self._handoffs.get(handoff_id)

    def get_active_for_conversation(self, conversation_id: UUID) -> Handoff | None:
        return next(
            (
                h
                for h in self._handoffs.values()
                if h.conversation_id == conversation_id and h.status is not HandoffStatus.RESOLVED
            ),
            None,
        )

    def list_queue(self, status: HandoffStatus | None, limit: int) -> list[Handoff]:
        rows = [h for h in self._handoffs.values() if status is None or h.status is status]
        rows.sort(key=lambda h: (-h.priority.rank, h.created_at))
        return rows[:limit]

    def claim(self, handoff_id: UUID, agent_id: UUID, now: datetime) -> Handoff | None:
        with self._lock:
            handoff = self._handoffs.get(handoff_id)
            if handoff is None or handoff.status is not HandoffStatus.OPEN:
                return None
            claimed = replace(
                handoff, status=HandoffStatus.CLAIMED, claimed_by=agent_id, claimed_at=now
            )
            self._handoffs[handoff_id] = claimed
            return claimed

    def resolve(self, handoff_id: UUID, agent_id: UUID, note: str, now: datetime) -> Handoff | None:
        with self._lock:
            handoff = self._handoffs.get(handoff_id)
            if (
                handoff is None
                or handoff.status is not HandoffStatus.CLAIMED
                or handoff.claimed_by != agent_id
            ):
                return None
            resolved = replace(
                handoff, status=HandoffStatus.RESOLVED, resolved_at=now, resolution_note=note
            )
            self._handoffs[handoff_id] = resolved
            return resolved

    def set_contact(self, handoff_id: UUID, email: str) -> Handoff | None:
        with self._lock:
            handoff = self._handoffs.get(handoff_id)
            if handoff is None:
                return None
            updated = replace(handoff, contact_email=email or None)
            self._handoffs[handoff_id] = updated
            return updated

    def add_feedback(self, feedback: AnswerFeedback) -> None:
        with self._lock:
            self._feedback[(feedback.message_id, feedback.agent_user_id)] = feedback

    def list_feedback(self, limit: int) -> list[AnswerFeedback]:
        rows = sorted(self._feedback.values(), key=lambda f: f.created_at, reverse=True)
        return rows[:limit]
