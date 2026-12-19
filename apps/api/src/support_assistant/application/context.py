"""Per-request context passed explicitly to use cases and tools (no globals)."""

from __future__ import annotations

from dataclasses import dataclass

from support_assistant.domain.documents import Audience
from support_assistant.domain.identity import VerifiedCustomer


@dataclass(frozen=True, slots=True)
class RequestContext:
    request_id: str = "-"
    customer: VerifiedCustomer | None = None
    conversation_id: str | None = None

    @property
    def is_verified(self) -> bool:
        return self.customer is not None

    @property
    def audiences(self) -> frozenset[Audience]:
        """Document audiences this caller may be answered from. Internal is never included."""
        if self.is_verified:
            return frozenset({Audience.PUBLIC, Audience.CUSTOMER})
        return frozenset({Audience.PUBLIC})
