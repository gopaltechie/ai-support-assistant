"""Ports for accounts, sessions, password hashing, rate limiting and conversations."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol
from uuid import UUID

from support_assistant.domain.accounts import (
    Conversation,
    SessionRecord,
    StoredMessage,
    UserRecord,
)


class UserRepository(Protocol):
    def get_by_username(self, username: str) -> UserRecord | None: ...

    def get(self, user_id: UUID) -> UserRecord | None: ...

    def save(self, user: UserRecord) -> None:
        """Insert or update by username (used by seeding and password changes)."""
        ...

    def record_failed_login(
        self, user_id: UUID, *, now: datetime, max_attempts: int, lock_for: timedelta
    ) -> UserRecord | None:
        """Atomically count a failure; lock the account when the limit is reached."""
        ...

    def record_successful_login(self, user_id: UUID, *, new_hash: str | None = None) -> None:
        """Clear the failure counter and lock; optionally store an upgraded password hash."""
        ...


class SessionStore(Protocol):
    def create(self, session: SessionRecord) -> None: ...

    def get(self, token_hash: str) -> SessionRecord | None: ...

    def touch(self, token_hash: str, last_seen_at: datetime) -> None: ...

    def delete(self, token_hash: str) -> None: ...

    def delete_for_user(self, user_id: UUID) -> int: ...


class PasswordHasher(Protocol):
    def hash(self, password: str) -> str: ...

    def verify(self, password_hash: str, password: str) -> bool:
        """Constant-effort check; never raises for a wrong or malformed hash."""
        ...

    def needs_rehash(self, password_hash: str) -> bool: ...


@dataclass(frozen=True, slots=True)
class RateDecision:
    allowed: bool
    retry_after_seconds: int = 0


class RateLimiter(Protocol):
    def hit(self, key: str, *, limit: int, window_seconds: int) -> RateDecision:
        """Count one event for `key`; deny when more than `limit` fall inside the window."""
        ...


class ConversationRepository(Protocol):
    def create(self, owner_user_id: UUID | None, now: datetime) -> Conversation: ...

    def get(self, conversation_id: UUID) -> Conversation | None: ...

    def append(self, message: StoredMessage) -> None: ...

    def recent(
        self, conversation_id: UUID, limit: int, *, include_shadow: bool = False
    ) -> list[StoredMessage]:
        """The latest `limit` messages, oldest first. Shadow drafts are staff-only."""
        ...

    def count(self, conversation_id: UUID) -> int:
        """Messages the customer can see (shadow drafts excluded)."""
        ...

    def sample_answers(self, since: datetime, limit: int) -> list[StoredMessage]:
        """A random sample of customer-visible assistant answers created since `since`."""
        ...

    def get_message(self, message_id: UUID) -> StoredMessage | None: ...

    def list_for_user(self, user_id: UUID, limit: int) -> list[Conversation]: ...
