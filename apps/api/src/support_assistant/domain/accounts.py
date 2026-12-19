"""Accounts, sessions and conversations: plain data with no framework or storage knowledge."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from support_assistant.domain.identity import VerifiedCustomer


class Role(StrEnum):
    CUSTOMER = "customer"
    AGENT = "agent"
    ADMIN = "admin"


@dataclass(frozen=True, slots=True)
class UserRecord:
    id: UUID
    username: str  # stored lowercase
    password_hash: str
    role: Role
    display_name: str
    customer_id: str | None = None  # CRM identity; set only for customers
    failed_attempts: int = 0
    locked_until: datetime | None = None
    disabled: bool = False

    def is_locked(self, now: datetime) -> bool:
        return self.locked_until is not None and self.locked_until > now


@dataclass(frozen=True, slots=True)
class SessionRecord:
    token_hash: str  # sha256 of the cookie value; the raw token is never stored
    user_id: UUID
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime  # absolute lifetime


@dataclass(frozen=True, slots=True)
class Principal:
    """The authenticated caller. `customer` exists only for customers with a CRM identity."""

    user_id: UUID
    username: str
    display_name: str
    role: Role
    customer: VerifiedCustomer | None = None


@dataclass(frozen=True, slots=True)
class Conversation:
    id: UUID
    owner_user_id: UUID | None  # None = anonymous visitor
    created_at: datetime


@dataclass(frozen=True, slots=True)
class StoredMessage:
    id: UUID
    conversation_id: UUID
    role: str  # "user" | "assistant"
    content: str
    created_at: datetime
    citations: tuple[dict[str, Any], ...] = field(default=())
    # Outcome flags for assistant messages: tools used, abstained, failed, handoff_id.
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def is_shadow(self) -> bool:
        """An AI draft written for staff only. Never shown to, or counted for, the customer."""
        return self.meta.get("shadow") is True
