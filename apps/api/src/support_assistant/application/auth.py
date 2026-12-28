"""Authentication use case: the only place a `VerifiedCustomer` is ever created (ADR 0004).

Design notes
- One failure message for unknown user, wrong password, locked and disabled accounts, and a
  password check is always performed, so neither the response nor its timing reveals which.
- Throttling is layered: per-IP and per-username rate limits stop guessing at speed; a lockout
  caps guessing per account; a locked account does not extend its own lock (no lock-out DoS).
- Session tokens are random, stored only as a SHA-256 hash, and expire both after idling and
  after an absolute lifetime.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import NoReturn

from support_assistant.application.ports.accounts import (
    PasswordHasher,
    RateLimiter,
    SessionStore,
    UserRepository,
)
from support_assistant.application.ports.clock import Clock
from support_assistant.domain.accounts import Principal, Role, SessionRecord, UserRecord
from support_assistant.domain.errors import AuthenticationFailed, RateLimited
from support_assistant.domain.identity import mint_verified_customer
from support_assistant.observability.logging import get_logger

_log = get_logger(__name__)

GENERIC_FAILURE = "Invalid username or password, or the account is temporarily locked."
MAX_CREDENTIAL_LENGTH = 128  # bounds hashing work an attacker can force per request
_TOUCH_INTERVAL = timedelta(seconds=60)


@dataclass(frozen=True, slots=True)
class AuthSettings:
    max_failed_attempts: int = 5
    lockout: timedelta = timedelta(minutes=15)
    session_idle: timedelta = timedelta(minutes=30)
    session_lifetime: timedelta = timedelta(hours=8)
    login_limit_per_ip: int = 20
    login_limit_per_user: int = 10
    login_window_seconds: int = 300


@dataclass(frozen=True, slots=True)
class LoginResult:
    token: str  # raw session token; goes into the cookie, never into storage or logs
    principal: Principal
    expires_at: datetime


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class AuthService:
    def __init__(
        self,
        users: UserRepository,
        sessions: SessionStore,
        hasher: PasswordHasher,
        limiter: RateLimiter,
        clock: Clock,
        settings: AuthSettings | None = None,
    ) -> None:
        self._users = users
        self._sessions = sessions
        self._hasher = hasher
        self._limiter = limiter
        self._clock = clock
        self._settings = settings or AuthSettings()
        # Verified against when the user does not exist, to equalise work.
        self._decoy_hash = hasher.hash(secrets.token_urlsafe(16))

    # ----------------------------------------------------------------------------- login
    def login(self, username: str, password: str, client_ip: str) -> LoginResult:
        cfg = self._settings
        name = username.strip().lower()
        self._throttle(client_ip, name)

        user = self._users.get_by_username(name) if self._plausible(name, password) else None
        now = self._clock.now()
        candidate_hash = user.password_hash if user else self._decoy_hash
        password_ok = self._hasher.verify(candidate_hash, password[:MAX_CREDENTIAL_LENGTH])

        if user is None:
            self._fail("unknown_user", client_ip)
        if user.disabled or user.is_locked(now):
            self._fail("blocked", client_ip, user)
        if not password_ok:
            updated = self._users.record_failed_login(
                user.id,
                now=now,
                max_attempts=cfg.max_failed_attempts,
                lock_for=cfg.lockout,
            )
            if updated is not None and updated.is_locked(now):
                _log.warning("account_locked", user_id=str(user.id), ip=client_ip)
            self._fail("bad_password", client_ip, user)

        new_hash = (
            self._hasher.hash(password) if self._hasher.needs_rehash(user.password_hash) else None
        )
        self._users.record_successful_login(user.id, new_hash=new_hash)

        token = secrets.token_urlsafe(32)
        expires_at = now + cfg.session_lifetime
        self._sessions.create(
            SessionRecord(
                hash_token(token), user.id, created_at=now, last_seen_at=now, expires_at=expires_at
            )
        )
        _log.info("login_succeeded", user_id=str(user.id), role=user.role.value)
        return LoginResult(token, self._principal(user), expires_at)

    # ------------------------------------------------------------------------ per-request
    def authenticate(self, token: str | None) -> Principal | None:
        """Resolve a session cookie to a principal, or None for anonymous callers."""
        if not token or len(token) > 200:
            return None
        key = hash_token(token)
        session = self._sessions.get(key)
        if session is None:
            return None
        now = self._clock.now()
        cfg = self._settings
        if now >= session.expires_at or now - session.last_seen_at > cfg.session_idle:
            self._sessions.delete(key)
            return None
        user = self._users.get(session.user_id)
        if user is None or user.disabled:
            self._sessions.delete(key)
            return None
        if now - session.last_seen_at > _TOUCH_INTERVAL:
            self._sessions.touch(key, now)
        return self._principal(user)

    def logout(self, token: str | None) -> None:
        if token:
            self._sessions.delete(hash_token(token))

    def logout_everywhere(self, principal: Principal) -> int:
        return self._sessions.delete_for_user(principal.user_id)

    # ---------------------------------------------------------------------------- helpers
    def _principal(self, user: UserRecord) -> Principal:
        customer = (
            mint_verified_customer(user.id, user.customer_id)
            if user.role is Role.CUSTOMER and user.customer_id
            else None
        )
        return Principal(user.id, user.username, user.display_name, user.role, customer)

    @staticmethod
    def _plausible(username: str, password: str) -> bool:
        return 0 < len(username) <= 64 and 0 < len(password) <= MAX_CREDENTIAL_LENGTH

    def _throttle(self, client_ip: str, username: str) -> None:
        cfg = self._settings
        for key, limit in (
            (f"login:ip:{client_ip}", cfg.login_limit_per_ip),
            (f"login:user:{username[:64]}", cfg.login_limit_per_user),
        ):
            decision = self._limiter.hit(key, limit=limit, window_seconds=cfg.login_window_seconds)
            if not decision.allowed:
                _log.warning("login_rate_limited", ip=client_ip)
                raise RateLimited("Too many sign-in attempts. Please wait and try again.")

    @staticmethod
    def _fail(reason: str, client_ip: str, user: UserRecord | None = None) -> NoReturn:
        _log.info(
            "login_failed",
            reason=reason,
            ip=client_ip,
            user_id=str(user.id) if user else None,
        )
        raise AuthenticationFailed(GENERIC_FAILURE)
