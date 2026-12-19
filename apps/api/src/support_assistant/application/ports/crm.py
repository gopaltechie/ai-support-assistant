"""Ports for the customer record system and the audit trail.

Every `CRMClient` method takes a `VerifiedCustomer` as its first argument. That type can only be
minted by the authentication use case, so a read of another customer's data cannot be expressed
by any caller, including the model (ADR 0004).
"""

from __future__ import annotations

from typing import Protocol

from support_assistant.domain.crm import (
    AuditEvent,
    CRMData,
    CustomerProfile,
    Order,
    Subscription,
    Ticket,
)
from support_assistant.domain.identity import VerifiedCustomer


class CRMClient(Protocol):
    def get_profile(self, customer: VerifiedCustomer) -> CustomerProfile | None: ...

    def list_orders(self, customer: VerifiedCustomer, limit: int) -> list[Order]:
        """Newest first."""
        ...

    def get_order(self, customer: VerifiedCustomer, order_id: str) -> Order | None:
        """None when the order does not exist *or* belongs to someone else."""
        ...

    def get_subscription(self, customer: VerifiedCustomer) -> Subscription | None: ...

    def list_tickets(self, customer: VerifiedCustomer, limit: int) -> list[Ticket]:
        """Most recently updated first."""
        ...


class MockCRMLoader(Protocol):
    """Implemented by the mock stores only: replace the whole dataset."""

    def load(self, data: CRMData) -> None: ...


class AuditLog(Protocol):
    def record(self, event: AuditEvent) -> None:
        """Append-only. Raises when the event cannot be stored; callers treat that as a failure."""
        ...

    def for_customer(self, customer_id: str, limit: int) -> list[AuditEvent]: ...
