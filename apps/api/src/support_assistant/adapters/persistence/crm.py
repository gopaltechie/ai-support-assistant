"""Postgres-backed mock CRM and append-only audit log.

Every read is scoped by `customer_id` taken from the `VerifiedCustomer`; there is no query that
filters by an identifier supplied from outside the authentication boundary.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from sqlalchemy import Engine, RowMapping, text

from support_assistant.domain.crm import (
    AuditEvent,
    CRMData,
    CustomerProfile,
    Order,
    OrderItem,
    OrderStatus,
    Subscription,
    SubscriptionStatus,
    Ticket,
    TicketStatus,
)
from support_assistant.domain.identity import VerifiedCustomer

_ORDER_COLUMNS = (
    "order_id, customer_id, placed_on, status, total_cents, currency, items, carrier, "
    "tracking_number, estimated_delivery, delivered_on, return_eligible_until"
)


def _order(row: RowMapping) -> Order:
    return Order(
        order_id=row["order_id"],
        customer_id=row["customer_id"],
        placed_on=row["placed_on"],
        status=OrderStatus(row["status"]),
        total_cents=row["total_cents"],
        currency=row["currency"],
        items=tuple(OrderItem(**item) for item in row["items"]),
        carrier=row["carrier"],
        tracking_number=row["tracking_number"],
        estimated_delivery=row["estimated_delivery"],
        delivered_on=row["delivered_on"],
        return_eligible_until=row["return_eligible_until"],
    )


class PgMockCRM:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def load(self, data: CRMData) -> None:
        with self._engine.begin() as connection:
            connection.execute(
                text("TRUNCATE crm_tickets, crm_subscriptions, crm_orders, crm_customers CASCADE")
            )
            for c in data.customers:
                connection.execute(
                    text(
                        "INSERT INTO crm_customers VALUES "
                        "(:customer_id, :full_name, :email, :tier, :member_since, :loyalty_points)"
                    ),
                    {
                        "customer_id": c.customer_id,
                        "full_name": c.full_name,
                        "email": c.email,
                        "tier": c.tier,
                        "member_since": c.member_since,
                        "loyalty_points": c.loyalty_points,
                    },
                )
            for o in data.orders:
                connection.execute(
                    text(
                        f"INSERT INTO crm_orders ({_ORDER_COLUMNS}) VALUES (:order_id, "
                        ":customer_id, :placed_on, :status, :total_cents, :currency, "
                        "CAST(:items AS jsonb), :carrier, :tracking_number, :estimated_delivery, "
                        ":delivered_on, :return_eligible_until)"
                    ),
                    {
                        "order_id": o.order_id,
                        "customer_id": o.customer_id,
                        "placed_on": o.placed_on,
                        "status": o.status.value,
                        "total_cents": o.total_cents,
                        "currency": o.currency,
                        "items": json.dumps(
                            [
                                {"name": i.name, "quantity": i.quantity, "unit_cents": i.unit_cents}
                                for i in o.items
                            ]
                        ),
                        "carrier": o.carrier,
                        "tracking_number": o.tracking_number,
                        "estimated_delivery": o.estimated_delivery,
                        "delivered_on": o.delivered_on,
                        "return_eligible_until": o.return_eligible_until,
                    },
                )
            for s in data.subscriptions:
                connection.execute(
                    text(
                        "INSERT INTO crm_subscriptions VALUES "
                        "(:customer_id, :plan, :status, :price_cents, :currency, :renews_on)"
                    ),
                    {
                        "customer_id": s.customer_id,
                        "plan": s.plan,
                        "status": s.status.value,
                        "price_cents": s.price_cents,
                        "currency": s.currency,
                        "renews_on": s.renews_on,
                    },
                )
            for t in data.tickets:
                connection.execute(
                    text(
                        "INSERT INTO crm_tickets VALUES "
                        "(:ticket_id, :customer_id, :subject, :status, :opened_on, :last_update_on)"
                    ),
                    {
                        "ticket_id": t.ticket_id,
                        "customer_id": t.customer_id,
                        "subject": t.subject,
                        "status": t.status.value,
                        "opened_on": t.opened_on,
                        "last_update_on": t.last_update_on,
                    },
                )

    def _one(self, sql: str, params: Mapping[str, Any]) -> RowMapping | None:
        with self._engine.connect() as connection:
            return connection.execute(text(sql), params).mappings().first()

    def _all(self, sql: str, params: Mapping[str, Any]) -> list[RowMapping]:
        with self._engine.connect() as connection:
            return list(connection.execute(text(sql), params).mappings().all())

    def get_profile(self, customer: VerifiedCustomer) -> CustomerProfile | None:
        row = self._one(
            "SELECT customer_id, full_name, email, tier, member_since, loyalty_points "
            "FROM crm_customers WHERE customer_id = :c",
            {"c": customer.customer_id},
        )
        return CustomerProfile(**row) if row else None

    def list_orders(self, customer: VerifiedCustomer, limit: int) -> list[Order]:
        rows = self._all(
            f"SELECT {_ORDER_COLUMNS} FROM crm_orders WHERE customer_id = :c "
            "ORDER BY placed_on DESC, order_id DESC LIMIT :n",
            {"c": customer.customer_id, "n": limit},
        )
        return [_order(r) for r in rows]

    def get_order(self, customer: VerifiedCustomer, order_id: str) -> Order | None:
        row = self._one(
            f"SELECT {_ORDER_COLUMNS} FROM crm_orders WHERE customer_id = :c AND order_id = :o",
            {"c": customer.customer_id, "o": order_id},
        )
        return _order(row) if row else None

    def get_subscription(self, customer: VerifiedCustomer) -> Subscription | None:
        row = self._one(
            "SELECT customer_id, plan, status, price_cents, currency, renews_on "
            "FROM crm_subscriptions WHERE customer_id = :c",
            {"c": customer.customer_id},
        )
        return Subscription(**{**row, "status": SubscriptionStatus(row["status"])}) if row else None

    def list_tickets(self, customer: VerifiedCustomer, limit: int) -> list[Ticket]:
        rows = self._all(
            "SELECT ticket_id, customer_id, subject, status, opened_on, last_update_on "
            "FROM crm_tickets WHERE customer_id = :c "
            "ORDER BY last_update_on DESC, ticket_id DESC LIMIT :n",
            {"c": customer.customer_id, "n": limit},
        )
        return [Ticket(**{**r, "status": TicketStatus(r["status"])}) for r in rows]


class PgAuditLog:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def record(self, event: AuditEvent) -> None:
        with self._engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO audit_events (occurred_at, actor_user_id, customer_id, action,
                        resource, outcome, request_id, conversation_id, detail)
                    VALUES (:occurred_at, :actor, :customer, :action, :resource, :outcome,
                        :request_id, :conversation_id, CAST(:detail AS jsonb))
                    """
                ),
                {
                    "occurred_at": event.occurred_at,
                    "actor": event.actor_user_id,
                    "customer": event.customer_id,
                    "action": event.action,
                    "resource": event.resource,
                    "outcome": event.outcome,
                    "request_id": event.request_id,
                    "conversation_id": event.conversation_id,
                    "detail": json.dumps(event.detail),
                },
            )

    def for_customer(self, customer_id: str, limit: int) -> list[AuditEvent]:
        with self._engine.connect() as connection:
            rows = (
                connection.execute(
                    text(
                        "SELECT occurred_at, actor_user_id, customer_id, action, resource, "
                        "outcome, request_id, conversation_id, detail FROM audit_events "
                        "WHERE customer_id = :c ORDER BY id DESC LIMIT :n"
                    ),
                    {"c": customer_id, "n": limit},
                )
                .mappings()
                .all()
            )
        return [
            AuditEvent(
                r["occurred_at"],
                r["actor_user_id"],
                r["customer_id"],
                r["action"],
                r["resource"],
                r["outcome"],
                r["request_id"],
                r["conversation_id"],
                r["detail"],
            )
            for r in rows
        ]
