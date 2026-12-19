"""CRM records as the assistant sees them.

Deliberately minimal: no street address, phone number, payment instrument or full email. What the
model never receives it cannot leak (data minimisation is a control, not a nicety).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from typing import Any


class OrderStatus(StrEnum):
    PROCESSING = "processing"
    SHIPPED = "shipped"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"
    RETURNED = "returned"


class SubscriptionStatus(StrEnum):
    ACTIVE = "active"
    PAST_DUE = "past_due"
    CANCELLED = "cancelled"


class TicketStatus(StrEnum):
    OPEN = "open"
    PENDING = "pending"
    RESOLVED = "resolved"


@dataclass(frozen=True, slots=True)
class CustomerProfile:
    customer_id: str
    full_name: str
    email: str
    tier: str
    member_since: date
    loyalty_points: int

    @property
    def masked_email(self) -> str:
        local, _, domain = self.email.partition("@")
        return f"{local[:1]}***@{domain}" if domain else "***"


@dataclass(frozen=True, slots=True)
class OrderItem:
    name: str
    quantity: int
    unit_cents: int


@dataclass(frozen=True, slots=True)
class Order:
    order_id: str
    customer_id: str
    placed_on: date
    status: OrderStatus
    total_cents: int
    currency: str = "USD"
    items: tuple[OrderItem, ...] = ()
    carrier: str | None = None
    tracking_number: str | None = None
    estimated_delivery: date | None = None
    delivered_on: date | None = None
    return_eligible_until: date | None = None


@dataclass(frozen=True, slots=True)
class Subscription:
    customer_id: str
    plan: str
    status: SubscriptionStatus
    price_cents: int
    currency: str
    renews_on: date | None


@dataclass(frozen=True, slots=True)
class Ticket:
    ticket_id: str
    customer_id: str
    subject: str
    status: TicketStatus
    opened_on: date
    last_update_on: date


@dataclass(frozen=True, slots=True)
class CRMData:
    """A complete mock dataset, loadable into any CRM store."""

    customers: tuple[CustomerProfile, ...] = ()
    orders: tuple[Order, ...] = ()
    subscriptions: tuple[Subscription, ...] = ()
    tickets: tuple[Ticket, ...] = ()

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> CRMData:
        def day(value: str | None) -> date | None:
            return date.fromisoformat(value) if value else None

        orders = tuple(
            Order(
                order_id=o["order_id"],
                customer_id=o["customer_id"],
                placed_on=date.fromisoformat(o["placed_on"]),
                status=OrderStatus(o["status"]),
                total_cents=o["total_cents"],
                currency=o.get("currency", "USD"),
                items=tuple(OrderItem(**i) for i in o.get("items", [])),
                carrier=o.get("carrier"),
                tracking_number=o.get("tracking_number"),
                estimated_delivery=day(o.get("estimated_delivery")),
                delivered_on=day(o.get("delivered_on")),
                return_eligible_until=day(o.get("return_eligible_until")),
            )
            for o in raw.get("orders", [])
        )
        return cls(
            customers=tuple(
                CustomerProfile(**{**c, "member_since": date.fromisoformat(c["member_since"])})
                for c in raw.get("customers", [])
            ),
            orders=orders,
            subscriptions=tuple(
                Subscription(
                    **{
                        **s,
                        "status": SubscriptionStatus(s["status"]),
                        "renews_on": day(s.get("renews_on")),
                    }
                )
                for s in raw.get("subscriptions", [])
            ),
            tickets=tuple(
                Ticket(
                    **{
                        **t,
                        "status": TicketStatus(t["status"]),
                        "opened_on": date.fromisoformat(t["opened_on"]),
                        "last_update_on": date.fromisoformat(t["last_update_on"]),
                    }
                )
                for t in raw.get("tickets", [])
            ),
        )


@dataclass(frozen=True, slots=True)
class AuditEvent:
    """One access to customer data. Contains identifiers and outcomes, never field values."""

    occurred_at: Any  # datetime; typed loosely to keep the domain import-free of clocks
    actor_user_id: str
    customer_id: str
    action: str
    resource: str | None
    outcome: str  # ok | not_found | error
    request_id: str
    conversation_id: str | None
    detail: dict[str, Any] = field(default_factory=dict)
