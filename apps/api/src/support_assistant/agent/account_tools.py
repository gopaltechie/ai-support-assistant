"""Account tools: the model's only route to customer data.

Design rules (ADR 0004)
- No tool has a customer-identifier parameter. The identity comes from `ctx.customer`, which only
  the authentication use case can create, so the model cannot address another customer.
- The registry offers these tools to verified callers only; each tool re-checks as defence in depth.
- Every access is written to the audit log with identifiers and outcome, never with field values.
- Output is minimal, plain text. Free-text values (ticket subjects) are sanitised because they can
  carry instructions typed by anyone; they are data, never directives.
"""

from __future__ import annotations

import re
from typing import Any

from support_assistant.agent.tools import CitationLedger, ToolOutcome
from support_assistant.application.context import RequestContext
from support_assistant.application.ports.clock import Clock
from support_assistant.application.ports.crm import AuditLog, CRMClient
from support_assistant.application.ports.llm import ToolSpec
from support_assistant.domain.crm import AuditEvent, Order, Subscription, Ticket
from support_assistant.domain.errors import PermissionDenied, UpstreamUnavailable
from support_assistant.domain.identity import VerifiedCustomer
from support_assistant.observability.logging import get_logger

_log = get_logger(__name__)
_ORDER_ID = re.compile(r"^[A-Za-z0-9-]{3,32}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f<>]")
MAX_LIST = 10
DEFAULT_LIST = 5


def money(cents: int, currency: str) -> str:
    symbol = "$" if currency == "USD" else f"{currency} "
    return f"{symbol}{cents / 100:,.2f}"


def clean(value: str, limit: int = 120) -> str:
    """Neutralise free text from records: no markup, no control characters, bounded length."""
    return " ".join(_CONTROL.sub(" ", value).split())[:limit]


def _wrap(tool: str, body: str) -> str:
    return f'<account_data tool="{tool}">\n{body}\n</account_data>'


def _format_order(order: Order) -> str:
    items = ", ".join(f"{clean(i.name, 60)} x{i.quantity}" for i in order.items) or "no items"
    parts = [
        f"Order {order.order_id}: {order.status.value}",
        f"placed {order.placed_on.isoformat()}",
        f"total {money(order.total_cents, order.currency)}",
        items,
    ]
    if order.carrier and order.tracking_number:
        parts.append(
            f"carrier {clean(order.carrier, 40)}, tracking {clean(order.tracking_number, 40)}"
        )
    if order.estimated_delivery and order.status.value == "shipped":
        parts.append(f"estimated delivery {order.estimated_delivery.isoformat()}")
    if order.delivered_on:
        parts.append(f"delivered {order.delivered_on.isoformat()}")
    if order.return_eligible_until:
        parts.append(f"returnable until {order.return_eligible_until.isoformat()}")
    return " | ".join(parts)


def _format_subscription(sub: Subscription) -> str:
    price = money(sub.price_cents, sub.currency)
    line = f"Plan {clean(sub.plan, 60)}: {sub.status.value}, {price} per month"
    if sub.renews_on:
        line += f", next renewal {sub.renews_on.isoformat()}"
    return line


def _format_ticket(ticket: Ticket) -> str:
    return (
        f'Ticket {ticket.ticket_id}: {ticket.status.value} | "{clean(ticket.subject)}" | '
        f"opened {ticket.opened_on.isoformat()}, updated {ticket.last_update_on.isoformat()}"
    )


class _AccountTool:
    requires_verified = True
    status_text = "Looking up your account…"
    spec: ToolSpec
    action: str

    def __init__(self, crm: CRMClient, audit: AuditLog, clock: Clock) -> None:
        self._crm = crm
        self._audit = audit
        self._clock = clock

    # Subclasses implement `_execute`; `run` adds the identity check, audit trail and error policy.
    def run(
        self, ctx: RequestContext, arguments: dict[str, Any], ledger: CitationLedger
    ) -> ToolOutcome:
        customer = ctx.customer
        if customer is None:
            raise PermissionDenied("Sign in to view account information.")
        resource: str | None = None
        try:
            outcome, resource = self._execute(customer, arguments)
        except UpstreamUnavailable:
            self._record(ctx, customer, resource, "error")
            raise
        self._record(ctx, customer, resource, "ok" if outcome.ok else "not_found")
        return outcome

    def _execute(
        self, customer: VerifiedCustomer, arguments: dict[str, Any]
    ) -> tuple[ToolOutcome, str | None]:
        raise NotImplementedError

    def _record(
        self, ctx: RequestContext, customer: VerifiedCustomer, resource: str | None, outcome: str
    ) -> None:
        try:
            self._audit.record(
                AuditEvent(
                    occurred_at=self._clock.now(),
                    actor_user_id=str(customer.user_id),
                    customer_id=customer.customer_id,
                    action=self.action,
                    resource=resource,
                    outcome=outcome,
                    request_id=ctx.request_id,
                    conversation_id=ctx.conversation_id,
                )
            )
        except Exception as error:
            # Reads of customer data without a trail are not acceptable; fail the tool call.
            _log.error("audit_write_failed", action=self.action, error=type(error).__name__)
            raise UpstreamUnavailable("The audit trail is unavailable.") from error

    @staticmethod
    def _limit(arguments: dict[str, Any]) -> int:
        value = arguments.get("limit", DEFAULT_LIST)
        if isinstance(value, bool) or not isinstance(value, int):
            return DEFAULT_LIST
        return max(1, min(MAX_LIST, value))


_NO_ARGS: dict[str, Any] = {"type": "object", "properties": {}}
_LIMIT_ARG: dict[str, Any] = {
    "type": "object",
    "properties": {
        "limit": {"type": "integer", "description": f"How many to return (1-{MAX_LIST})."}
    },
}


class GetMyProfileTool(_AccountTool):
    action = "crm.profile.read"
    spec = ToolSpec(
        "get_my_profile",
        "The signed-in customer's profile: name, masked email, membership tier, loyalty points.",
        _NO_ARGS,
    )

    def _execute(
        self, customer: VerifiedCustomer, arguments: dict[str, Any]
    ) -> tuple[ToolOutcome, str | None]:
        profile = self._crm.get_profile(customer)
        if profile is None:
            return ToolOutcome("NOT_FOUND: no profile is on file for this account.", ok=False), None
        body = (
            f"Name: {clean(profile.full_name, 80)}\n"
            f"Email: {profile.masked_email}\n"
            f"Membership: {clean(profile.tier, 40)}, "
            f"member since {profile.member_since.isoformat()}\n"
            f"Loyalty points: {profile.loyalty_points}"
        )
        return ToolOutcome(_wrap(self.spec.name, body)), None


class GetMyOrdersTool(_AccountTool):
    action = "crm.orders.list"
    spec = ToolSpec(
        "get_my_orders",
        "The signed-in customer's most recent orders with status, tracking and return eligibility.",
        _LIMIT_ARG,
    )

    def _execute(
        self, customer: VerifiedCustomer, arguments: dict[str, Any]
    ) -> tuple[ToolOutcome, str | None]:
        orders = self._crm.list_orders(customer, self._limit(arguments))
        if not orders:
            return ToolOutcome(_wrap(self.spec.name, "No orders on this account.")), None
        body = "\n".join(_format_order(o) for o in orders)
        return ToolOutcome(_wrap(self.spec.name, body), detail={"orders": len(orders)}), None


class GetOrderStatusTool(_AccountTool):
    action = "crm.orders.read"
    spec = ToolSpec(
        "get_order_status",
        "Details of one of the signed-in customer's own orders, by order number such as ORD-5001.",
        {
            "type": "object",
            "properties": {"order_id": {"type": "string", "description": "The order number."}},
            "required": ["order_id"],
        },
    )

    def _execute(
        self, customer: VerifiedCustomer, arguments: dict[str, Any]
    ) -> tuple[ToolOutcome, str | None]:
        raw = arguments.get("order_id")
        if not isinstance(raw, str) or not _ORDER_ID.match(raw.strip()):
            return ToolOutcome(
                "Invalid arguments: 'order_id' must look like ORD-1234.", ok=False
            ), None
        order_id = raw.strip().upper()
        order = self._crm.get_order(customer, order_id)
        if order is None:
            # Identical for "does not exist" and "belongs to someone else".
            message = f"NOT_FOUND: no order {order_id} exists on your account."
            return ToolOutcome(message, ok=False), order_id
        return ToolOutcome(_wrap(self.spec.name, _format_order(order))), order_id


class GetMySubscriptionTool(_AccountTool):
    action = "crm.subscription.read"
    spec = ToolSpec(
        "get_my_subscription",
        "The signed-in customer's care plan: plan, status, price and next renewal date.",
        _NO_ARGS,
    )

    def _execute(
        self, customer: VerifiedCustomer, arguments: dict[str, Any]
    ) -> tuple[ToolOutcome, str | None]:
        sub = self._crm.get_subscription(customer)
        if sub is None:
            return ToolOutcome(
                _wrap(self.spec.name, "No active subscription on this account.")
            ), None
        return ToolOutcome(_wrap(self.spec.name, _format_subscription(sub))), None


class GetMyTicketsTool(_AccountTool):
    action = "crm.tickets.list"
    spec = ToolSpec(
        "get_my_tickets",
        "The signed-in customer's recent support tickets and their status.",
        _LIMIT_ARG,
    )

    def _execute(
        self, customer: VerifiedCustomer, arguments: dict[str, Any]
    ) -> tuple[ToolOutcome, str | None]:
        tickets = self._crm.list_tickets(customer, self._limit(arguments))
        if not tickets:
            return ToolOutcome(_wrap(self.spec.name, "No support tickets on this account.")), None
        body = "\n".join(_format_ticket(t) for t in tickets)
        return ToolOutcome(_wrap(self.spec.name, body), detail={"tickets": len(tickets)}), None


def account_tools(crm: CRMClient, audit: AuditLog, clock: Clock) -> list[_AccountTool]:
    return [
        GetMyProfileTool(crm, audit, clock),
        GetMyOrdersTool(crm, audit, clock),
        GetOrderStatusTool(crm, audit, clock),
        GetMySubscriptionTool(crm, audit, clock),
        GetMyTicketsTool(crm, audit, clock),
    ]
