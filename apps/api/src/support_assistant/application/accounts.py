"""Account provisioning with a password policy. Used by seeding and, later, admin tooling."""

from __future__ import annotations

import re
from uuid import uuid4

from support_assistant.application.ports.accounts import PasswordHasher, UserRepository
from support_assistant.domain.accounts import Role, UserRecord
from support_assistant.domain.errors import ValidationFailed

MIN_PASSWORD_LENGTH = 12
_USERNAME = re.compile(r"^[a-z0-9][a-z0-9._-]{1,63}$")


def provision_user(
    users: UserRepository,
    hasher: PasswordHasher,
    *,
    username: str,
    password: str,
    role: Role,
    display_name: str,
    customer_id: str | None = None,
) -> UserRecord:
    name = username.strip().lower()
    if not _USERNAME.match(name):
        raise ValidationFailed(
            "Username must be 2-64 characters: lowercase letters, digits, '.', '_' or '-'."
        )
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValidationFailed(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
    if len(password) > 128:
        raise ValidationFailed("Password must be at most 128 characters.")
    if password.lower() == name:
        raise ValidationFailed("Password must not equal the username.")
    if role is Role.CUSTOMER and not customer_id:
        raise ValidationFailed("Customers need a customer_id.")
    if role is not Role.CUSTOMER and customer_id:
        raise ValidationFailed("Only customers carry a customer_id.")

    existing = users.get_by_username(name)
    user = UserRecord(
        id=existing.id if existing else uuid4(),
        username=name,
        password_hash=hasher.hash(password),
        role=role,
        display_name=display_name.strip() or name,
        customer_id=customer_id,
    )
    users.save(user)
    return user
