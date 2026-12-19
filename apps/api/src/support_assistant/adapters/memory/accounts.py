"""In-memory accounts, sessions and conversations (tests and the offline profile)."""

from __future__ import annotations

import threading
from dataclasses import replace
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from support_assistant.domain.accounts import (
    Conversation,
    SessionRecord,
    StoredMessage,
    UserRecord,
)


class InMemoryUserRepository:
    def __init__(self) -> None:
        self._by_id: dict[UUID, UserRecord] = {}
        self._lock = threading.Lock()

    def get_by_username(self, username: str) -> UserRecord | None:
        return next((u for u in self._by_id.values() if u.username == username), None)

    def get(self, user_id: UUID) -> UserRecord | None:
        return self._by_id.get(user_id)

    def save(self, user: UserRecord) -> None:
        with self._lock:
            existing = self.get_by_username(user.username)
            if existing is not None:
                del self._by_id[existing.id]
                user = replace(user, id=existing.id)
            self._by_id[user.id] = user

    def record_failed_login(
        self, user_id: UUID, *, now: datetime, max_attempts: int, lock_for: timedelta
    ) -> UserRecord | None:
        with self._lock:
            user = self._by_id.get(user_id)
            if user is None:
                return None
            attempts = user.failed_attempts + 1
            locked_until = now + lock_for if attempts >= max_attempts else user.locked_until
            updated = replace(
                user,
                failed_attempts=0 if attempts >= max_attempts else attempts,
                locked_until=locked_until,
            )
            self._by_id[user_id] = updated
            return updated

    def record_successful_login(self, user_id: UUID, *, new_hash: str | None = None) -> None:
        with self._lock:
            user = self._by_id.get(user_id)
            if user is not None:
                self._by_id[user_id] = replace(
                    user,
                    failed_attempts=0,
                    locked_until=None,
                    password_hash=new_hash or user.password_hash,
                )


class InMemorySessionStore:
    def __init__(self) -> None:
        self._sessions: dict[str, SessionRecord] = {}

    def create(self, session: SessionRecord) -> None:
        self._sessions[session.token_hash] = session

    def get(self, token_hash: str) -> SessionRecord | None:
        return self._sessions.get(token_hash)

    def touch(self, token_hash: str, last_seen_at: datetime) -> None:
        session = self._sessions.get(token_hash)
        if session is not None:
            self._sessions[token_hash] = replace(session, last_seen_at=last_seen_at)

    def delete(self, token_hash: str) -> None:
        self._sessions.pop(token_hash, None)

    def delete_for_user(self, user_id: UUID) -> int:
        doomed = [k for k, v in self._sessions.items() if v.user_id == user_id]
        for key in doomed:
            del self._sessions[key]
        return len(doomed)


class InMemoryConversationRepository:
    def __init__(self) -> None:
        self._conversations: dict[UUID, Conversation] = {}
        self._messages: dict[UUID, list[StoredMessage]] = {}
        self._lock = threading.Lock()

    def create(self, owner_user_id: UUID | None, now: datetime) -> Conversation:
        conversation = Conversation(uuid4(), owner_user_id, now)
        with self._lock:
            self._conversations[conversation.id] = conversation
            self._messages[conversation.id] = []
        return conversation

    def get(self, conversation_id: UUID) -> Conversation | None:
        return self._conversations.get(conversation_id)

    def append(self, message: StoredMessage) -> None:
        with self._lock:
            self._messages[message.conversation_id].append(message)

    def recent(self, conversation_id: UUID, limit: int) -> list[StoredMessage]:
        return list(self._messages.get(conversation_id, [])[-limit:])

    def count(self, conversation_id: UUID) -> int:
        return len(self._messages.get(conversation_id, []))

    def get_message(self, message_id: UUID) -> StoredMessage | None:
        for messages in self._messages.values():
            for message in messages:
                if message.id == message_id:
                    return message
        return None

    def list_for_user(self, user_id: UUID, limit: int) -> list[Conversation]:
        mine = [c for c in self._conversations.values() if c.owner_user_id == user_id]
        return sorted(mine, key=lambda c: c.created_at, reverse=True)[:limit]
