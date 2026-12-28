"""Postgres-backed handoffs and agent feedback."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, RowMapping, text

from support_assistant.domain.escalation import (
    AnswerFeedback,
    Handoff,
    HandoffReason,
    HandoffStatus,
    Priority,
)

_COLUMNS = (
    "id, conversation_id, reason, priority, status, intent, summary, tried, sources, "
    "created_at, requester_user_id, customer_id, contact_email, claimed_by, claimed_at, "
    "resolved_at, resolution_note"
)


def _handoff(row: RowMapping) -> Handoff:
    return Handoff(
        id=row["id"],
        conversation_id=row["conversation_id"],
        reason=HandoffReason(row["reason"]),
        priority=Priority(row["priority"]),
        status=HandoffStatus(row["status"]),
        intent=row["intent"],
        summary=row["summary"],
        tried=tuple(row["tried"]),
        sources=tuple(row["sources"]),
        created_at=row["created_at"],
        requester_user_id=row["requester_user_id"],
        customer_id=row["customer_id"],
        contact_email=row["contact_email"],
        claimed_by=row["claimed_by"],
        claimed_at=row["claimed_at"],
        resolved_at=row["resolved_at"],
        resolution_note=row["resolution_note"],
    )


class PgHandoffRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def create(self, handoff: Handoff) -> None:
        with self._engine.begin() as connection:
            connection.execute(
                text(
                    f"""
                    INSERT INTO handoffs ({_COLUMNS}) VALUES (:id, :conversation_id, :reason,
                        :priority, :status, :intent, :summary, CAST(:tried AS jsonb),
                        CAST(:sources AS jsonb), :created_at, :requester_user_id, :customer_id,
                        :contact_email, :claimed_by, :claimed_at, :resolved_at, :resolution_note)
                    """
                ),
                {
                    "id": handoff.id,
                    "conversation_id": handoff.conversation_id,
                    "reason": handoff.reason.value,
                    "priority": handoff.priority.value,
                    "status": handoff.status.value,
                    "intent": handoff.intent,
                    "summary": handoff.summary,
                    "tried": json.dumps(list(handoff.tried)),
                    "sources": json.dumps(list(handoff.sources)),
                    "created_at": handoff.created_at,
                    "requester_user_id": handoff.requester_user_id,
                    "customer_id": handoff.customer_id,
                    "contact_email": handoff.contact_email,
                    "claimed_by": handoff.claimed_by,
                    "claimed_at": handoff.claimed_at,
                    "resolved_at": handoff.resolved_at,
                    "resolution_note": handoff.resolution_note,
                },
            )

    def _one(self, sql: str, params: dict[str, Any]) -> Handoff | None:
        with self._engine.begin() as connection:
            row = connection.execute(text(sql), params).mappings().first()
        return _handoff(row) if row else None

    def get(self, handoff_id: UUID) -> Handoff | None:
        return self._one(f"SELECT {_COLUMNS} FROM handoffs WHERE id = :id", {"id": handoff_id})

    def get_active_for_conversation(self, conversation_id: UUID) -> Handoff | None:
        return self._one(
            f"SELECT {_COLUMNS} FROM handoffs WHERE conversation_id = :c "
            "AND status <> 'resolved' ORDER BY created_at LIMIT 1",
            {"c": conversation_id},
        )

    def list_queue(self, status: HandoffStatus | None, limit: int) -> list[Handoff]:
        with self._engine.connect() as connection:
            rows = (
                connection.execute(
                    text(
                        f"SELECT {_COLUMNS} FROM handoffs "
                        "WHERE (CAST(:s AS text) IS NULL OR status = :s) "
                        "ORDER BY CASE priority WHEN 'urgent' THEN 3 WHEN 'high' THEN 2 "
                        "WHEN 'normal' THEN 1 ELSE 0 END DESC, created_at LIMIT :n"
                    ),
                    {"s": status.value if status else None, "n": limit},
                )
                .mappings()
                .all()
            )
        return [_handoff(r) for r in rows]

    def claim(self, handoff_id: UUID, agent_id: UUID, now: datetime) -> Handoff | None:
        # Single conditional UPDATE: two agents racing for one handoff cannot both win.
        return self._one(
            f"UPDATE handoffs SET status = 'claimed', claimed_by = :a, claimed_at = :now "
            f"WHERE id = :id AND status = 'open' RETURNING {_COLUMNS}",
            {"id": handoff_id, "a": agent_id, "now": now},
        )

    def resolve(self, handoff_id: UUID, agent_id: UUID, note: str, now: datetime) -> Handoff | None:
        return self._one(
            f"UPDATE handoffs SET status = 'resolved', resolved_at = :now, resolution_note = :note "
            f"WHERE id = :id AND status = 'claimed' AND claimed_by = :a RETURNING {_COLUMNS}",
            {"id": handoff_id, "a": agent_id, "note": note, "now": now},
        )

    def set_contact(self, handoff_id: UUID, email: str) -> Handoff | None:
        return self._one(
            f"UPDATE handoffs SET contact_email = NULLIF(:e, '') WHERE id = :id "
            f"RETURNING {_COLUMNS}",
            {"id": handoff_id, "e": email},
        )

    def add_feedback(self, feedback: AnswerFeedback) -> None:
        with self._engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO answer_feedback
                        (message_id, agent_user_id, rating, note, created_at)
                    VALUES (:m, :a, :r, :n, :t)
                    ON CONFLICT (message_id, agent_user_id) DO UPDATE SET
                        rating = EXCLUDED.rating, note = EXCLUDED.note,
                        created_at = EXCLUDED.created_at
                    """
                ),
                {
                    "m": feedback.message_id,
                    "a": feedback.agent_user_id,
                    "r": feedback.rating,
                    "n": feedback.note,
                    "t": feedback.created_at,
                },
            )

    def list_feedback(self, limit: int) -> list[AnswerFeedback]:
        with self._engine.connect() as connection:
            rows = (
                connection.execute(
                    text(
                        "SELECT message_id, agent_user_id, rating, note, created_at "
                        "FROM answer_feedback ORDER BY created_at DESC LIMIT :n"
                    ),
                    {"n": limit},
                )
                .mappings()
                .all()
            )
        return [AnswerFeedback(**row) for row in rows]
