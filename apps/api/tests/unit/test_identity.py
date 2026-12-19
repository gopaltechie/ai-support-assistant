"""The VerifiedCustomer type is the structural guard behind ADR 0004."""

from __future__ import annotations

import re
from pathlib import Path
from uuid import uuid4

import pytest

from support_assistant.application.context import RequestContext
from support_assistant.domain.documents import Audience
from support_assistant.domain.identity import VerifiedCustomer, mint_verified_customer

SRC = Path(__file__).resolve().parents[2] / "src" / "support_assistant"


def test_cannot_be_constructed_directly() -> None:
    with pytest.raises(TypeError, match="authentication use case"):
        VerifiedCustomer(user_id=uuid4(), customer_id="C-1")


def test_cannot_be_forged_with_a_guessed_token() -> None:
    with pytest.raises(TypeError):
        VerifiedCustomer(user_id=uuid4(), customer_id="C-1", _mint=object())


def test_mint_issues_a_usable_identity() -> None:
    identity = mint_verified_customer(uuid4(), "C-1")
    assert identity.customer_id == "C-1"
    assert "_mint" not in repr(identity)


def test_only_the_auth_use_case_may_mint_identities() -> None:
    allowed = {"domain/identity.py", "application/auth.py"}
    offenders = [
        path.relative_to(SRC).as_posix()
        for path in SRC.rglob("*.py")
        if re.search(r"\bmint_verified_customer\b", path.read_text(encoding="utf-8"))
        and path.relative_to(SRC).as_posix() not in allowed
    ]
    assert offenders == []


def test_audiences_by_tier_never_include_internal() -> None:
    anonymous = RequestContext()
    verified = RequestContext(customer=mint_verified_customer(uuid4(), "C-1"))
    assert anonymous.audiences == {Audience.PUBLIC}
    assert verified.audiences == {Audience.PUBLIC, Audience.CUSTOMER}
