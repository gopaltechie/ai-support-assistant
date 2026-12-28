"""One contract for the mock CRM and audit log across memory and Postgres."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from support_assistant.adapters.memory.crm import InMemoryAuditLog, InMemoryCRM
from support_assistant.adapters.persistence.crm import PgAuditLog, PgMockCRM
from support_assistant.adapters.persistence.database import create_db_engine
from support_assistant.application.ports.crm import AuditLog, CRMClient, MockCRMLoader
from support_assistant.domain.crm import AuditEvent, CRMData, OrderStatus
from support_assistant.domain.identity import mint_verified_customer
from tests.fakes import crm_data

ALICE = mint_verified_customer(uuid4(), "C-1001")
BOB = mint_verified_customer(uuid4(), "C-1002")
NOBODY = mint_verified_customer(uuid4(), "C-0000")


@dataclass
class Stores:
    crm: CRMClient
    loader: MockCRMLoader
    audit: AuditLog
    engine: object = None


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.integration)])
def stores(request: pytest.FixtureRequest) -> Iterator[Stores]:
    if request.param == "memory":
        crm = InMemoryCRM()
        crm.load(crm_data())
        yield Stores(crm, crm, InMemoryAuditLog())
        return
    engine = create_db_engine(request.getfixturevalue("db_url"))
    pg = PgMockCRM(engine)
    pg.load(crm_data())
    yield Stores(pg, pg, PgAuditLog(engine), engine)
    engine.dispose()


def test_profile_is_scoped_by_customer(stores: Stores) -> None:
    alice = stores.crm.get_profile(ALICE)
    assert alice is not None and alice.full_name == "Alice Carter" and alice.loyalty_points == 1240
    bob = stores.crm.get_profile(BOB)
    assert bob is not None and bob.customer_id == "C-1002"
    assert stores.crm.get_profile(NOBODY) is None


def test_orders_are_newest_first_scoped_and_limited(stores: Stores) -> None:
    orders = stores.crm.list_orders(ALICE, 10)
    assert [o.order_id for o in orders] == ["ORD-5003", "ORD-5002", "ORD-5001"]
    assert {o.customer_id for o in orders} == {"C-1001"}
    assert [o.order_id for o in stores.crm.list_orders(ALICE, 2)] == ["ORD-5003", "ORD-5002"]
    assert stores.crm.list_orders(NOBODY, 10) == []


def test_order_fields_roundtrip(stores: Stores) -> None:
    order = stores.crm.get_order(ALICE, "ORD-5002")
    assert order is not None
    assert order.status is OrderStatus.SHIPPED and order.total_cents == 4999
    assert order.carrier == "FedEx" and order.tracking_number == "FX-77120934"
    assert order.estimated_delivery is not None and order.items[0].name == "Lumio Wall Mount"
    delivered = stores.crm.get_order(ALICE, "ORD-5001")
    assert delivered is not None and delivered.return_eligible_until is not None
    assert len(delivered.items) == 2


def test_another_customers_order_is_not_returned(stores: Stores) -> None:
    assert stores.crm.get_order(ALICE, "ORD-6001") is None
    assert stores.crm.get_order(BOB, "ORD-5001") is None
    assert stores.crm.get_order(BOB, "ORD-6001") is not None
    assert stores.crm.get_order(ALICE, "ORD-0000") is None


def test_subscription_and_tickets(stores: Stores) -> None:
    sub = stores.crm.get_subscription(BOB)
    assert sub is not None and sub.status.value == "past_due" and sub.price_cents == 1499
    assert stores.crm.get_subscription(NOBODY) is None
    tickets = stores.crm.list_tickets(ALICE, 10)
    assert [t.ticket_id for t in tickets] == ["T-9002", "T-9001"]  # most recently updated first
    assert [t.ticket_id for t in stores.crm.list_tickets(BOB, 10)] == ["T-9101"]


def test_load_replaces_the_whole_dataset(stores: Stores) -> None:
    stores.loader.load(CRMData())
    assert stores.crm.get_profile(ALICE) is None and stores.crm.list_orders(ALICE, 5) == []
    stores.loader.load(crm_data())
    assert stores.crm.get_profile(ALICE) is not None


# ---------------------------------------------------------------------------- audit log
def event(customer: str, action: str, request_id: str) -> AuditEvent:
    return AuditEvent(
        datetime.now(UTC), str(uuid4()), customer, action, "ORD-1", "ok", request_id, "conv-1",
        {"k": "v"},
    )  # fmt: skip


def test_audit_events_are_listed_newest_first_per_customer(stores: Stores) -> None:
    customer = f"C-{uuid4().hex[:8]}"  # the Postgres log is append-only, so isolate by key
    stores.audit.record(event(customer, "a", "r1"))
    stores.audit.record(event(customer, "b", "r2"))
    stores.audit.record(event("C-other", "c", "r3"))
    events = stores.audit.for_customer(customer, 10)
    assert [e.action for e in events] == ["b", "a"]
    assert events[0].detail == {"k": "v"} and events[0].resource == "ORD-1"
    assert len(stores.audit.for_customer(customer, 1)) == 1


@pytest.mark.integration
def test_postgres_audit_log_is_append_only(stores: Stores) -> None:
    if stores.engine is None:
        pytest.skip("append-only enforcement lives in the database")
    customer = f"C-{uuid4().hex[:8]}"
    stores.audit.record(event(customer, "a", "r1"))
    for statement in (
        "UPDATE audit_events SET outcome = 'tampered' WHERE customer_id = :c",
        "DELETE FROM audit_events WHERE customer_id = :c",
        "TRUNCATE audit_events",
    ):
        with pytest.raises(DBAPIError, match="append-only"), stores.engine.begin() as connection:  # type: ignore[attr-defined]
            connection.execute(text(statement), {"c": customer})
    assert [e.outcome for e in stores.audit.for_customer(customer, 5)] == ["ok"]
