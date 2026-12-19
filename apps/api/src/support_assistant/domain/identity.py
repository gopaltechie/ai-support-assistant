"""Verified identity.

A `VerifiedCustomer` can only be created by the authentication use case. Every CRM
operation requires one, and no tool exposed to the model accepts a customer identifier,
so a cross-customer read cannot be expressed through the model (ADR 0004).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID

_MINT = object()


@dataclass(frozen=True, slots=True)
class VerifiedCustomer:
    user_id: UUID
    customer_id: str
    _mint: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._mint is not _MINT:
            raise TypeError("VerifiedCustomer can only be issued by the authentication use case")


def mint_verified_customer(user_id: UUID, customer_id: str) -> VerifiedCustomer:
    """Issue a verified identity. Import this only from `application.auth`."""
    return VerifiedCustomer(user_id=user_id, customer_id=customer_id, _mint=_MINT)
