"""One contract for users, sessions and conversations across the memory and Postgres stores."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text

from support_assistant.adapters.memory.accounts import (
    InMemoryConversationRepository,
    InMemorySessionStore,
    InMemoryUserRepository,
)
from support_assistant.adapters.persistence.accounts import (
    PgConversationRepository,
    PgSessionStore,
    PgUserRepository,
)
from support_assistant.adapters.persistence.database import create_db_engine
from support_assistant.application.ports.accounts import (
    ConversationRepository,
    SessionStore,
    UserRepository,
)
from support_assistant.domain.accounts import Role, SessionRecord, StoredMessage, UserRecord

NOW = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)


@dataclass
class Stores:
    users: UserRepository
    sessions: SessionStore
    conversations: ConversationRepository


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.integration)])
def stores(request: pytest.FixtureRequest) -> Iterator[Stores]:
    if request.param == "memory":
        yield Stores(
            InMemoryUserRepository(), InMemorySessionStore(), InMemoryConversationRepository()
        )
        return
    engine = create_db_engine(request.getfixturevalue("db_url"))
    with engine.begin() as connection:
        connection.execute(text("TRUNCATE users CASCADE"))
        connection.execute(text("TRUNCATE conversations CASCADE"))
    yield Stores(PgUserRepository(engine), PgSessionStore(engine), PgConversationRepository(engine))
    engine.dispose()


def user(name: str = "alice", **overrides: object) -> UserRecord:
    values: dict[str, object] = {
        "id": uuid4(),
        "username": name,
        "password_hash": "hash-1",
        "role": Role.CUSTOMER,
        "display_name": name.title(),
        "customer_id": "C-1001",
        **overrides,
    }
    return UserRecord(**values)  # type: ignore[arg-type]


# ------------------------------------------------------------------------------- users
def test_user_roundtrip_by_name_and_id(stores: Stores) -> None:
    saved = user()
    stores.users.save(saved)
    assert stores.users.get_by_username("alice") == saved
    assert stores.users.get(saved.id) == saved
    assert stores.users.get_by_username("nobody") is None
    assert stores.users.get(uuid4()) is None


def test_save_updates_in_place_by_username(stores: Stores) -> None:
    first = user(password_hash="old")
    stores.users.save(first)
    stores.users.save(user(password_hash="new"))  # a different id, same username
    found = stores.users.get_by_username("alice")
    assert found is not None and found.password_hash == "new"


def test_failed_logins_lock_the_account_at_the_limit(stores: Stores) -> None:
    saved = user()
    stores.users.save(saved)
    lock = timedelta(minutes=15)
    for _ in range(2):
        result = stores.users.record_failed_login(saved.id, now=NOW, max_attempts=3, lock_for=lock)
        assert result is not None and not result.is_locked(NOW)
    locked = stores.users.record_failed_login(saved.id, now=NOW, max_attempts=3, lock_for=lock)
    assert locked is not None and locked.is_locked(NOW)
    assert locked.locked_until == NOW + lock and locked.failed_attempts == 0
    assert not locked.is_locked(NOW + timedelta(minutes=16))


def test_successful_login_clears_counters_and_can_upgrade_the_hash(stores: Stores) -> None:
    saved = user()
    stores.users.save(saved)
    stores.users.record_failed_login(saved.id, now=NOW, max_attempts=2, lock_for=timedelta(hours=1))
    stores.users.record_failed_login(saved.id, now=NOW, max_attempts=2, lock_for=timedelta(hours=1))
    stores.users.record_successful_login(saved.id, new_hash="hash-2")
    found = stores.users.get(saved.id)
    assert found is not None
    assert found.failed_attempts == 0 and found.locked_until is None
    assert found.password_hash == "hash-2"
    stores.users.record_successful_login(saved.id)
    after = stores.users.get(saved.id)
    assert after is not None and after.password_hash == "hash-2"  # kept when no new hash


def test_failure_on_unknown_user_is_a_no_op(stores: Stores) -> None:
    assert (
        stores.users.record_failed_login(uuid4(), now=NOW, max_attempts=3, lock_for=timedelta(1))
        is None
    )


# ----------------------------------------------------------------------------- sessions
def session_for(owner: UserRecord, token_hash: str = "t1") -> SessionRecord:
    return SessionRecord(token_hash, owner.id, NOW, NOW, NOW + timedelta(hours=8))


def test_session_lifecycle(stores: Stores) -> None:
    owner = user()
    stores.users.save(owner)
    stores.sessions.create(session_for(owner))
    assert stores.sessions.get("t1") == session_for(owner)
    later = NOW + timedelta(minutes=5)
    stores.sessions.touch("t1", later)
    touched = stores.sessions.get("t1")
    assert touched is not None and touched.last_seen_at == later
    stores.sessions.delete("t1")
    assert stores.sessions.get("t1") is None
    stores.sessions.delete("t1")  # idempotent


def test_delete_for_user_only_removes_that_users_sessions(stores: Stores) -> None:
    alice, bob = user("alice"), user("bob", customer_id="C-1002")
    stores.users.save(alice)
    stores.users.save(bob)
    stores.sessions.create(session_for(alice, "a1"))
    stores.sessions.create(session_for(alice, "a2"))
    stores.sessions.create(session_for(bob, "b1"))
    assert stores.sessions.delete_for_user(alice.id) == 2
    assert stores.sessions.get("b1") is not None and stores.sessions.get("a1") is None


# -------------------------------------------------------------------------- conversations
def message(conversation_id, role: str, content: str, minute: int) -> StoredMessage:  # type: ignore[no-untyped-def]
    return StoredMessage(
        uuid4(), conversation_id, role, content, NOW + timedelta(minutes=minute),
        ({"index": 1, "source_path": "a.md"},) if role == "assistant" else (),
    )  # fmt: skip


def test_conversation_ownership_and_messages(stores: Stores) -> None:
    owner = user()
    stores.users.save(owner)
    mine = stores.conversations.create(owner.id, NOW)
    anonymous = stores.conversations.create(None, NOW)
    assert stores.conversations.get(mine.id) == mine
    assert stores.conversations.get(anonymous.id).owner_user_id is None  # type: ignore[union-attr]
    assert stores.conversations.get(uuid4()) is None
    assert [c.id for c in stores.conversations.list_for_user(owner.id, 10)] == [mine.id]


def test_recent_returns_the_latest_window_oldest_first(stores: Stores) -> None:
    conversation = stores.conversations.create(None, NOW)
    for i in range(6):
        stores.conversations.append(
            message(conversation.id, "user" if i % 2 == 0 else "assistant", f"m{i}", i)
        )
    assert stores.conversations.count(conversation.id) == 6
    window = stores.conversations.recent(conversation.id, 4)
    assert [m.content for m in window] == ["m2", "m3", "m4", "m5"]
    assert window[1].citations == ({"index": 1, "source_path": "a.md"},)
    assert window[0].citations == ()


def test_deleting_a_user_removes_their_conversations_and_sessions(stores: Stores) -> None:
    # Postgres enforces this with ON DELETE CASCADE; the memory store has no delete API,
    # so this is asserted for the relational store only.
    if isinstance(stores.users, InMemoryUserRepository):
        pytest.skip("cascade is a relational-store guarantee")
    owner = user()
    stores.users.save(owner)
    stores.sessions.create(session_for(owner))
    conversation = stores.conversations.create(owner.id, NOW)
    engine = stores.users._engine  # type: ignore[attr-defined]
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM users WHERE id = :id"), {"id": owner.id})
    assert stores.sessions.get("t1") is None
    assert stores.conversations.get(conversation.id) is None
