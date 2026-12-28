"""Postgres-backed accounts, sessions and conversations (plain SQL, no ORM)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import Engine, RowMapping, text

from support_assistant.domain.accounts import (
    Conversation,
    Role,
    SessionRecord,
    StoredMessage,
    UserRecord,
)

_USER_COLUMNS = (
    "id, username, password_hash, role, display_name, customer_id, "
    "failed_attempts, locked_until, disabled"
)


def _user(row: RowMapping) -> UserRecord:
    return UserRecord(
        id=row["id"],
        username=row["username"],
        password_hash=row["password_hash"],
        role=Role(row["role"]),
        display_name=row["display_name"],
        customer_id=row["customer_id"],
        failed_attempts=row["failed_attempts"],
        locked_until=row["locked_until"],
        disabled=row["disabled"],
    )


def _message(row: RowMapping) -> StoredMessage:
    return StoredMessage(
        row["id"],
        row["conversation_id"],
        row["role"],
        row["content"],
        row["created_at"],
        tuple(row["citations"]),
        dict(row["meta"]),
    )


class PgUserRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get_by_username(self, username: str) -> UserRecord | None:
        with self._engine.connect() as connection:
            row = (
                connection.execute(
                    text(f"SELECT {_USER_COLUMNS} FROM users WHERE username = :u"), {"u": username}
                )
                .mappings()
                .first()
            )
        return _user(row) if row else None

    def get(self, user_id: UUID) -> UserRecord | None:
        with self._engine.connect() as connection:
            row = (
                connection.execute(
                    text(f"SELECT {_USER_COLUMNS} FROM users WHERE id = :id"), {"id": user_id}
                )
                .mappings()
                .first()
            )
        return _user(row) if row else None

    def save(self, user: UserRecord) -> None:
        with self._engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO users (id, username, password_hash, role, display_name,
                                       customer_id, failed_attempts, locked_until, disabled)
                    VALUES (:id, :username, :password_hash, :role, :display_name,
                            :customer_id, :failed_attempts, :locked_until, :disabled)
                    ON CONFLICT (username) DO UPDATE SET
                        password_hash = EXCLUDED.password_hash,
                        role = EXCLUDED.role,
                        display_name = EXCLUDED.display_name,
                        customer_id = EXCLUDED.customer_id,
                        failed_attempts = EXCLUDED.failed_attempts,
                        locked_until = EXCLUDED.locked_until,
                        disabled = EXCLUDED.disabled
                    """
                ),
                {
                    "id": user.id,
                    "username": user.username,
                    "password_hash": user.password_hash,
                    "role": user.role.value,
                    "display_name": user.display_name,
                    "customer_id": user.customer_id,
                    "failed_attempts": user.failed_attempts,
                    "locked_until": user.locked_until,
                    "disabled": user.disabled,
                },
            )

    def record_failed_login(
        self, user_id: UUID, *, now: datetime, max_attempts: int, lock_for: timedelta
    ) -> UserRecord | None:
        # One atomic statement: concurrent guesses cannot slip past the counter.
        with self._engine.begin() as connection:
            row = (
                connection.execute(
                    text(
                        f"""
                        UPDATE users SET
                            failed_attempts = CASE WHEN failed_attempts + 1 >= :max
                                                   THEN 0 ELSE failed_attempts + 1 END,
                            locked_until    = CASE WHEN failed_attempts + 1 >= :max
                                                   THEN CAST(:now AS timestamptz) + :lock_for
                                                   ELSE locked_until END
                        WHERE id = :id
                        RETURNING {_USER_COLUMNS}
                        """
                    ),
                    {"id": user_id, "max": max_attempts, "now": now, "lock_for": lock_for},
                )
                .mappings()
                .first()
            )
        return _user(row) if row else None

    def record_successful_login(self, user_id: UUID, *, new_hash: str | None = None) -> None:
        with self._engine.begin() as connection:
            connection.execute(
                text(
                    """
                    UPDATE users SET failed_attempts = 0, locked_until = NULL,
                                     password_hash = COALESCE(:new_hash, password_hash)
                    WHERE id = :id
                    """
                ),
                {"id": user_id, "new_hash": new_hash},
            )


class PgSessionStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def create(self, session: SessionRecord) -> None:
        with self._engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO sessions (token_hash, user_id, created_at, last_seen_at, expires_at)
                    VALUES (:token_hash, :user_id, :created_at, :last_seen_at, :expires_at)
                    """
                ),
                {
                    "token_hash": session.token_hash,
                    "user_id": session.user_id,
                    "created_at": session.created_at,
                    "last_seen_at": session.last_seen_at,
                    "expires_at": session.expires_at,
                },
            )

    def get(self, token_hash: str) -> SessionRecord | None:
        with self._engine.connect() as connection:
            row = (
                connection.execute(
                    text(
                        "SELECT token_hash, user_id, created_at, last_seen_at, expires_at "
                        "FROM sessions WHERE token_hash = :t"
                    ),
                    {"t": token_hash},
                )
                .mappings()
                .first()
            )
        return SessionRecord(**row) if row else None

    def touch(self, token_hash: str, last_seen_at: datetime) -> None:
        with self._engine.begin() as connection:
            connection.execute(
                text("UPDATE sessions SET last_seen_at = :ts WHERE token_hash = :t"),
                {"ts": last_seen_at, "t": token_hash},
            )

    def delete(self, token_hash: str) -> None:
        with self._engine.begin() as connection:
            connection.execute(
                text("DELETE FROM sessions WHERE token_hash = :t"), {"t": token_hash}
            )

    def delete_for_user(self, user_id: UUID) -> int:
        with self._engine.begin() as connection:
            result = connection.execute(
                text("DELETE FROM sessions WHERE user_id = :u"), {"u": user_id}
            )
        return result.rowcount


class PgConversationRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def create(self, owner_user_id: UUID | None, now: datetime) -> Conversation:
        conversation = Conversation(uuid4(), owner_user_id, now)
        with self._engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO conversations (id, owner_user_id, created_at) "
                    "VALUES (:id, :owner, :created)"
                ),
                {"id": conversation.id, "owner": owner_user_id, "created": now},
            )
        return conversation

    def get(self, conversation_id: UUID) -> Conversation | None:
        with self._engine.connect() as connection:
            row = (
                connection.execute(
                    text("SELECT id, owner_user_id, created_at FROM conversations WHERE id = :id"),
                    {"id": conversation_id},
                )
                .mappings()
                .first()
            )
        return Conversation(row["id"], row["owner_user_id"], row["created_at"]) if row else None

    def append(self, message: StoredMessage) -> None:
        with self._engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO messages (id, conversation_id, role, content, citations, meta,
                                          created_at)
                    VALUES (:id, :cid, :role, :content, CAST(:citations AS jsonb),
                            CAST(:meta AS jsonb), :created)
                    """
                ),
                {
                    "id": message.id,
                    "cid": message.conversation_id,
                    "role": message.role,
                    "content": message.content,
                    "citations": json.dumps(list(message.citations)),
                    "meta": json.dumps(message.meta),
                    "created": message.created_at,
                },
            )

    def recent(
        self, conversation_id: UUID, limit: int, *, include_shadow: bool = False
    ) -> list[StoredMessage]:
        with self._engine.connect() as connection:
            rows = (
                connection.execute(
                    text(
                        """
                        SELECT id, conversation_id, role, content, citations, meta, created_at
                        FROM (SELECT * FROM messages WHERE conversation_id = :cid
                              AND (CAST(:shadow AS boolean)
                                   OR NOT COALESCE(CAST(meta->>'shadow' AS boolean), false))
                              ORDER BY seq DESC LIMIT :limit) latest
                        ORDER BY seq
                        """
                    ),
                    {"cid": conversation_id, "limit": limit, "shadow": include_shadow},
                )
                .mappings()
                .all()
            )
        return [_message(r) for r in rows]

    def get_message(self, message_id: UUID) -> StoredMessage | None:
        with self._engine.connect() as connection:
            row = (
                connection.execute(
                    text(
                        "SELECT id, conversation_id, role, content, citations, meta, created_at "
                        "FROM messages WHERE id = :id"
                    ),
                    {"id": message_id},
                )
                .mappings()
                .first()
            )
        return _message(row) if row else None

    def count(self, conversation_id: UUID) -> int:
        with self._engine.connect() as connection:
            value = connection.execute(
                text(
                    "SELECT count(*) FROM messages WHERE conversation_id = :cid "
                    "AND NOT COALESCE(CAST(meta->>'shadow' AS boolean), false)"
                ),
                {"cid": conversation_id},
            ).scalar_one()
        return int(value)

    def sample_answers(self, since: datetime, limit: int) -> list[StoredMessage]:
        with self._engine.connect() as connection:
            rows = (
                connection.execute(
                    text(
                        """
                        SELECT id, conversation_id, role, content, citations, meta, created_at
                        FROM messages
                        WHERE role = 'assistant' AND created_at >= :since
                          AND NOT COALESCE(CAST(meta->>'shadow' AS boolean), false)
                        ORDER BY random() LIMIT :limit
                        """
                    ),
                    {"since": since, "limit": limit},
                )
                .mappings()
                .all()
            )
        return [_message(r) for r in rows]

    def list_for_user(self, user_id: UUID, limit: int) -> list[Conversation]:
        with self._engine.connect() as connection:
            rows = (
                connection.execute(
                    text(
                        "SELECT id, owner_user_id, created_at FROM conversations "
                        "WHERE owner_user_id = :u ORDER BY created_at DESC LIMIT :limit"
                    ),
                    {"u": user_id, "limit": limit},
                )
                .mappings()
                .all()
            )
        return [Conversation(r["id"], r["owner_user_id"], r["created_at"]) for r in rows]
