"""In-memory mock CRM and audit log (tests and the offline profile)."""

from __future__ import annotations

import threading

from support_assistant.domain.crm import (
    AuditEvent,
    CRMData,
    CustomerProfile,
    Order,
    Subscription,
    Ticket,
)
from support_assistant.domain.identity import VerifiedCustomer


class InMemoryCRM:
    def __init__(self, data: CRMData | None = None) -> None:
        self._data = data or CRMData()

    def load(self, data: CRMData) -> None:
        self._data = data

    def get_profile(self, customer: VerifiedCustomer) -> CustomerProfile | None:
        return next(
            (c for c in self._data.customers if c.customer_id == customer.customer_id), None
        )

    def list_orders(self, customer: VerifiedCustomer, limit: int) -> list[Order]:
        mine = [o for o in self._data.orders if o.customer_id == customer.customer_id]
        return sorted(mine, key=lambda o: (o.placed_on, o.order_id), reverse=True)[:limit]

    def get_order(self, customer: VerifiedCustomer, order_id: str) -> Order | None:
        return next(
            (
                o
                for o in self._data.orders
                if o.order_id == order_id and o.customer_id == customer.customer_id
            ),
            None,
        )

    def get_subscription(self, customer: VerifiedCustomer) -> Subscription | None:
        return next(
            (s for s in self._data.subscriptions if s.customer_id == customer.customer_id), None
        )

    def list_tickets(self, customer: VerifiedCustomer, limit: int) -> list[Ticket]:
        mine = [t for t in self._data.tickets if t.customer_id == customer.customer_id]
        return sorted(mine, key=lambda t: (t.last_update_on, t.ticket_id), reverse=True)[:limit]


class InMemoryAuditLog:
    def __init__(self) -> None:
        self._events: list[AuditEvent] = []
        self._lock = threading.Lock()

    def record(self, event: AuditEvent) -> None:
        with self._lock:
            self._events.append(event)

    def for_customer(self, customer_id: str, limit: int) -> list[AuditEvent]:
        with self._lock:
            matching = [e for e in self._events if e.customer_id == customer_id]
        return matching[::-1][:limit]
