"""One contract for handoffs and agent feedback across memory and Postgres."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from support_assistant.adapters.memory.accounts import (
    InMemoryConversationRepository,
    InMemoryUserRepository,
)
from support_assistant.adapters.memory.handoffs import InMemoryHandoffRepository
from support_assistant.adapters.persistence.accounts import (
    PgConversationRepository,
    PgUserRepository,
)
from support_assistant.adapters.persistence.database import create_db_engine
from support_assistant.adapters.persistence.handoffs import PgHandoffRepository
from support_assistant.application.ports.accounts import ConversationRepository, UserRepository
from support_assistant.application.ports.escalation import HandoffRepository
from support_assistant.domain.accounts import Role, StoredMessage, UserRecord
from support_assistant.domain.escalation import (
    AnswerFeedback,
    Handoff,
    HandoffReason,
    HandoffStatus,
    Priority,
)

NOW = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)


@dataclass
class Stores:
    handoffs: HandoffRepository
    conversations: ConversationRepository
    users: UserRepository
    engine: object = None


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.integration)])
def stores(request: pytest.FixtureRequest) -> Iterator[Stores]:
    if request.param == "memory":
        yield Stores(
            InMemoryHandoffRepository(), InMemoryConversationRepository(), InMemoryUserRepository()
        )
        return
    engine = create_db_engine(request.getfixturevalue("db_url"))
    with engine.begin() as connection:
        connection.execute(text("TRUNCATE users, conversations CASCADE"))
    yield Stores(
        PgHandoffRepository(engine),
        PgConversationRepository(engine),
        PgUserRepository(engine),
        engine,
    )
    engine.dispose()


def agent(stores: Stores, name: str = "agent") -> UUID:
    user = UserRecord(uuid4(), name, "h", Role.AGENT, name.title())
    stores.users.save(user)
    return user.id


def handoff(
    stores: Stores,
    *,
    priority: Priority = Priority.NORMAL,
    minutes: int = 0,
    conversation: UUID | None = None,
) -> Handoff:
    cid = conversation or stores.conversations.create(None, NOW).id
    record = Handoff(
        id=uuid4(),
        conversation_id=cid,
        reason=HandoffReason.USER_REQUESTED,
        priority=priority,
        status=HandoffStatus.OPEN,
        intent="returns_refunds",
        summary="Customer wants a refund.",
        tried=("Searched the documentation",),
        sources=("returns-policy.md",),
        created_at=NOW + timedelta(minutes=minutes),
    )
    stores.handoffs.create(record)
    return record


def test_roundtrip_preserves_every_field(stores: Stores) -> None:
    saved = handoff(stores)
    assert stores.handoffs.get(saved.id) == saved
    assert stores.handoffs.get(uuid4()) is None
    assert saved.needs_contact is True


def test_active_handoff_lookup_ignores_resolved_ones(stores: Stores) -> None:
    saved = handoff(stores)
    assert stores.handoffs.get_active_for_conversation(saved.conversation_id) == saved
    who = agent(stores)
    stores.handoffs.claim(saved.id, who, NOW)
    assert stores.handoffs.get_active_for_conversation(saved.conversation_id) is not None
    stores.handoffs.resolve(saved.id, who, "done", NOW)
    assert stores.handoffs.get_active_for_conversation(saved.conversation_id) is None


def test_queue_orders_by_priority_then_age_and_filters_by_status(stores: Stores) -> None:
    old_normal = handoff(stores, minutes=0)
    urgent = handoff(stores, priority=Priority.URGENT, minutes=5)
    high = handoff(stores, priority=Priority.HIGH, minutes=3)
    newer_normal = handoff(stores, minutes=9)
    ordered = [h.id for h in stores.handoffs.list_queue(HandoffStatus.OPEN, 10)]
    assert ordered == [urgent.id, high.id, old_normal.id, newer_normal.id]
    assert len(stores.handoffs.list_queue(HandoffStatus.OPEN, 2)) == 2
    stores.handoffs.claim(urgent.id, agent(stores), NOW)
    assert [h.id for h in stores.handoffs.list_queue(HandoffStatus.CLAIMED, 10)] == [urgent.id]
    assert len(stores.handoffs.list_queue(None, 10)) == 4


def test_claim_is_exclusive(stores: Stores) -> None:
    saved = handoff(stores)
    first, second = agent(stores, "a1"), agent(stores, "a2")
    claimed = stores.handoffs.claim(saved.id, first, NOW)
    assert claimed is not None and claimed.status is HandoffStatus.CLAIMED
    assert claimed.claimed_by == first and claimed.claimed_at == NOW
    assert stores.handoffs.claim(saved.id, second, NOW) is None
    assert stores.handoffs.claim(uuid4(), first, NOW) is None


def test_only_the_holder_can_resolve_and_only_once(stores: Stores) -> None:
    saved = handoff(stores)
    first, second = agent(stores, "a1"), agent(stores, "a2")
    assert stores.handoffs.resolve(saved.id, first, "x", NOW) is None  # not claimed yet
    stores.handoffs.claim(saved.id, first, NOW)
    assert stores.handoffs.resolve(saved.id, second, "x", NOW) is None  # someone else's
    done = stores.handoffs.resolve(saved.id, first, "Refunded.", NOW + timedelta(hours=1))
    assert done is not None and done.status is HandoffStatus.RESOLVED
    assert done.resolution_note == "Refunded." and done.resolved_at == NOW + timedelta(hours=1)
    assert stores.handoffs.resolve(saved.id, first, "again", NOW) is None


def test_contact_can_be_set_and_cleared(stores: Stores) -> None:
    saved = handoff(stores)
    updated = stores.handoffs.set_contact(saved.id, "pat@example.com")
    assert updated is not None and updated.contact_email == "pat@example.com"
    assert updated.needs_contact is False
    cleared = stores.handoffs.set_contact(saved.id, "")
    assert cleared is not None and cleared.contact_email is None
    assert stores.handoffs.set_contact(uuid4(), "x@example.com") is None


def test_feedback_is_one_verdict_per_agent_and_message(stores: Stores) -> None:
    conversation = stores.conversations.create(None, NOW)
    message = StoredMessage(uuid4(), conversation.id, "assistant", "answer", NOW)
    stores.conversations.append(message)
    who = agent(stores)
    stores.handoffs.add_feedback(AnswerFeedback(message.id, who, "up", "", NOW))
    stores.handoffs.add_feedback(
        AnswerFeedback(message.id, who, "down", "wrong fee", NOW + timedelta(minutes=1))
    )
    rows = stores.handoffs.list_feedback(10)
    assert [(r.rating, r.note) for r in rows] == [("down", "wrong fee")]


def test_message_outcome_metadata_roundtrips(stores: Stores) -> None:
    conversation = stores.conversations.create(None, NOW)
    meta = {"tools": ["search_docs"], "abstained": True, "failed": False}
    message = StoredMessage(uuid4(), conversation.id, "assistant", "hi", NOW, ({"index": 1},), meta)
    stores.conversations.append(message)
    stored = stores.conversations.get_message(message.id)
    assert stored is not None and stored.meta == meta and stored.citations == ({"index": 1},)
    assert stores.conversations.recent(conversation.id, 5)[0].meta == meta
    assert stores.conversations.get_message(uuid4()) is None


@pytest.mark.integration
def test_postgres_allows_only_one_active_handoff_per_conversation(stores: Stores) -> None:
    if stores.engine is None:
        pytest.skip("uniqueness is enforced by a partial index in Postgres")
    first = handoff(stores)
    with pytest.raises(IntegrityError):
        handoff(stores, conversation=first.conversation_id)


def test_shadow_drafts_are_hidden_unless_asked_for(stores: Stores) -> None:
    conversation = stores.conversations.create(None, NOW)
    visible = StoredMessage(uuid4(), conversation.id, "assistant", "live", NOW)
    draft = StoredMessage(
        uuid4(),
        conversation.id,
        "assistant",
        "draft",
        NOW + timedelta(seconds=1),
        (),
        {"shadow": True},
    )
    stores.conversations.append(visible)
    stores.conversations.append(draft)
    assert [m.content for m in stores.conversations.recent(conversation.id, 10)] == ["live"]
    both = stores.conversations.recent(conversation.id, 10, include_shadow=True)
    assert [m.content for m in both] == ["live", "draft"] and both[1].is_shadow
    assert stores.conversations.count(conversation.id) == 1
    # Still addressable by id, so staff can rate a draft.
    assert stores.conversations.get_message(draft.id) is not None


def test_review_sample_is_recent_live_answers_only(stores: Stores) -> None:
    conversation = stores.conversations.create(None, NOW)
    live = StoredMessage(uuid4(), conversation.id, "assistant", "live", NOW)
    for message in (
        live,
        StoredMessage(uuid4(), conversation.id, "assistant", "draft", NOW, (), {"shadow": True}),
        StoredMessage(uuid4(), conversation.id, "assistant", "old", NOW - timedelta(days=30)),
        StoredMessage(uuid4(), conversation.id, "user", "question", NOW),
    ):
        stores.conversations.append(message)
    sample = stores.conversations.sample_answers(NOW - timedelta(days=7), 10)
    assert [m.id for m in sample] == [live.id]
