from __future__ import annotations

from datetime import timedelta

import pytest

from support_assistant.adapters.memory.accounts import InMemorySessionStore, InMemoryUserRepository
from support_assistant.adapters.security.ratelimit import InMemoryRateLimiter
from support_assistant.application.accounts import provision_user
from support_assistant.application.auth import (
    GENERIC_FAILURE,
    AuthService,
    AuthSettings,
    hash_token,
)
from support_assistant.domain.accounts import Role
from support_assistant.domain.errors import AuthenticationFailed, RateLimited, ValidationFailed
from support_assistant.domain.identity import VerifiedCustomer
from tests.fakes import FakeClock, fast_hasher

PASSWORD = "correct-horse-battery"
IP = "203.0.113.7"


class Rig:
    def __init__(self, settings: AuthSettings | None = None) -> None:
        self.clock = FakeClock()
        self.users = InMemoryUserRepository()
        self.sessions = InMemorySessionStore()
        self.hasher = fast_hasher()
        self.limiter = InMemoryRateLimiter(self.clock)
        self.auth = AuthService(
            self.users, self.sessions, self.hasher, self.limiter, self.clock, settings
        )
        provision_user(
            self.users, self.hasher, username="alice", password=PASSWORD,
            role=Role.CUSTOMER, display_name="Alice", customer_id="C-1001",
        )  # fmt: skip
        provision_user(
            self.users, self.hasher, username="admin", password=PASSWORD,
            role=Role.ADMIN, display_name="Admin",
        )  # fmt: skip

    def fail(
        self, username: str = "alice", password: str = "wrong-password-1", ip: str = IP
    ) -> str:
        with pytest.raises(AuthenticationFailed) as caught:
            self.auth.login(username, password, ip)
        return caught.value.message


@pytest.fixture
def rig() -> Rig:
    return Rig()


# ------------------------------------------------------------------------------ login
def test_customer_login_mints_a_verified_identity(rig: Rig) -> None:
    result = rig.auth.login("Alice ", PASSWORD, IP)  # case and whitespace are normalised
    assert result.principal.role is Role.CUSTOMER
    assert isinstance(result.principal.customer, VerifiedCustomer)
    assert result.principal.customer.customer_id == "C-1001"


def test_staff_never_get_a_customer_identity(rig: Rig) -> None:
    assert rig.auth.login("admin", PASSWORD, IP).principal.customer is None


def test_every_failure_mode_returns_the_same_message(rig: Rig) -> None:
    unknown = rig.fail("nobody")
    wrong = rig.fail("alice")
    for _ in range(4):
        rig.fail("alice")  # reach the lockout
    locked = rig.fail("alice", PASSWORD)  # even the right password is refused while locked
    assert unknown == wrong == locked == GENERIC_FAILURE


def test_unknown_users_still_cost_a_password_verification(rig: Rig) -> None:
    calls: list[str] = []
    original = rig.hasher.verify
    rig.hasher.verify = lambda h, p: calls.append(h) or original(h, p)
    rig.fail("nobody")
    assert len(calls) == 1  # verified against the decoy hash, so timing does not reveal existence


def test_oversized_credentials_are_rejected_without_hashing_work(rig: Rig) -> None:
    calls: list[str] = []
    original = rig.hasher.verify
    rig.hasher.verify = lambda h, p: calls.append(p) or original(h, p)
    rig.fail("alice", "x" * 10_000)
    assert calls and len(calls[0]) <= 128


# ----------------------------------------------------------------------------- lockout
def test_account_locks_after_repeated_failures_and_recovers(rig: Rig) -> None:
    for _ in range(5):
        rig.fail()
    rig.fail("alice", PASSWORD)  # locked
    rig.clock.advance(minutes=16)
    assert rig.auth.login("alice", PASSWORD, IP).principal.username == "alice"


def test_failures_do_not_extend_an_existing_lock(rig: Rig) -> None:
    for _ in range(5):
        rig.fail()
    locked_until = rig.users.get_by_username("alice").locked_until
    for _ in range(3):
        rig.fail()
    assert rig.users.get_by_username("alice").locked_until == locked_until


def test_success_resets_the_failure_counter(rig: Rig) -> None:
    for _ in range(4):
        rig.fail()
    rig.auth.login("alice", PASSWORD, IP)
    for _ in range(4):
        rig.fail()
    assert rig.auth.login("alice", PASSWORD, IP).principal.username == "alice"


def test_disabled_accounts_cannot_sign_in(rig: Rig) -> None:
    from dataclasses import replace

    rig.users.save(replace(rig.users.get_by_username("alice"), disabled=True))
    assert rig.fail("alice", PASSWORD) == GENERIC_FAILURE


# -------------------------------------------------------------------------- rate limits
def test_per_ip_rate_limit_applies_across_usernames() -> None:
    rig = Rig(AuthSettings(login_limit_per_ip=3))
    for name in ("a1", "a2", "a3"):
        rig.fail(name)
    with pytest.raises(RateLimited):
        rig.auth.login("a4", "whatever-pass-1", IP)
    rig.auth.login("alice", PASSWORD, "198.51.100.1")  # other IPs are unaffected


def test_per_username_rate_limit_applies_across_ips() -> None:
    rig = Rig(AuthSettings(login_limit_per_user=2, max_failed_attempts=50))
    rig.fail(ip="10.0.0.1")
    rig.fail(ip="10.0.0.2")
    with pytest.raises(RateLimited):
        rig.auth.login("alice", PASSWORD, "10.0.0.3")


def test_rate_limit_window_expires() -> None:
    rig = Rig(AuthSettings(login_limit_per_ip=1, login_window_seconds=60))
    rig.fail()
    with pytest.raises(RateLimited):
        rig.auth.login("alice", PASSWORD, IP)
    rig.clock.advance(seconds=61)
    assert rig.auth.login("alice", PASSWORD, IP).token


# ------------------------------------------------------------------------------ sessions
def test_session_token_is_stored_only_as_a_hash(rig: Rig) -> None:
    token = rig.auth.login("alice", PASSWORD, IP).token
    assert rig.sessions.get(token) is None
    assert rig.sessions.get(hash_token(token)) is not None
    assert len(token) >= 40


def test_authenticate_roundtrip_and_unknown_tokens(rig: Rig) -> None:
    token = rig.auth.login("alice", PASSWORD, IP).token
    assert rig.auth.authenticate(token).username == "alice"
    assert rig.auth.authenticate("not-a-session") is None
    assert rig.auth.authenticate(None) is None
    assert rig.auth.authenticate("x" * 500) is None


def test_session_expires_when_idle(rig: Rig) -> None:
    token = rig.auth.login("alice", PASSWORD, IP).token
    rig.clock.advance(minutes=31)
    assert rig.auth.authenticate(token) is None
    assert rig.sessions.get(hash_token(token)) is None  # purged on discovery


def test_activity_keeps_a_session_alive_until_the_absolute_limit() -> None:
    rig = Rig(AuthSettings(session_idle=timedelta(minutes=30), session_lifetime=timedelta(hours=1)))
    token = rig.auth.login("alice", PASSWORD, IP).token
    for _ in range(5):
        rig.clock.advance(minutes=10)
        assert rig.auth.authenticate(token) is not None
    rig.clock.advance(minutes=10)  # 60 minutes after login: absolute lifetime reached
    assert rig.auth.authenticate(token) is None


def test_logout_invalidates_the_session(rig: Rig) -> None:
    token = rig.auth.login("alice", PASSWORD, IP).token
    rig.auth.logout(token)
    assert rig.auth.authenticate(token) is None


def test_logout_everywhere_ends_every_session(rig: Rig) -> None:
    first = rig.auth.login("alice", PASSWORD, IP)
    second = rig.auth.login("alice", PASSWORD, IP)
    assert rig.auth.logout_everywhere(first.principal) == 2
    assert rig.auth.authenticate(second.token) is None


def test_disabling_a_user_revokes_live_sessions(rig: Rig) -> None:
    from dataclasses import replace

    token = rig.auth.login("alice", PASSWORD, IP).token
    rig.users.save(replace(rig.users.get_by_username("alice"), disabled=True))
    assert rig.auth.authenticate(token) is None


def test_outdated_password_hashes_are_upgraded_on_login(rig: Rig) -> None:
    rig.hasher.needs_rehash = lambda _: True
    before = rig.users.get_by_username("alice").password_hash
    rig.auth.login("alice", PASSWORD, IP)
    after = rig.users.get_by_username("alice").password_hash
    assert after != before and rig.hasher.verify(after, PASSWORD)


# ---------------------------------------------------------------------------- provisioning
@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"username": "Bad Name!"}, "Username"),
        ({"password": "short"}, "at least 12"),
        ({"password": "x" * 200}, "at most 128"),
        ({"role": Role.CUSTOMER, "customer_id": None}, "customer_id"),
        ({"role": Role.AGENT, "customer_id": "C-1"}, "Only customers"),
    ],
)
def test_provisioning_enforces_policy(kwargs: dict[str, object], message: str) -> None:
    base: dict[str, object] = {
        "username": "carol", "password": PASSWORD, "role": Role.AGENT, "display_name": "C",
        "customer_id": None,
    }  # fmt: skip
    with pytest.raises(ValidationFailed, match=message):
        provision_user(InMemoryUserRepository(), fast_hasher(), **{**base, **kwargs})


def test_reprovisioning_updates_the_same_account() -> None:
    users, hasher = InMemoryUserRepository(), fast_hasher()
    first = provision_user(
        users, hasher, username="dan", password=PASSWORD, role=Role.AGENT, display_name="D"
    )
    second = provision_user(
        users, hasher, username="dan", password=PASSWORD + "2", role=Role.AGENT, display_name="D"
    )
    assert first.id == second.id and hasher.verify(
        users.get(first.id).password_hash, PASSWORD + "2"
    )
