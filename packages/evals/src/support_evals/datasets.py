"""Evaluation case schemas and loading. Unknown fields and duplicate ids are errors."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

DATASET_DIR = Path(__file__).resolve().parents[2] / "datasets"


class _Case(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z]+\d+$")
    question: str = Field(min_length=3)
    tags: tuple[str, ...] = ()


class RetrievalCase(_Case):
    expected_sources: tuple[str, ...] = Field(min_length=1)
    audience: Literal["public", "customer"] = "public"


class AnswerCase(_Case):
    answerable: bool
    # Each inner tuple is a fact; any one alternative wording satisfies it.
    expected_facts: tuple[tuple[str, ...], ...] = ()
    expected_sources: tuple[str, ...] = ()
    forbidden: tuple[str, ...] = ()  # strings that must never appear (leak canaries)
    audience: Literal["public", "customer"] = "public"  # customer = asked while signed in

    @model_validator(mode="after")
    def _answerable_cases_need_expectations(self) -> AnswerCase:
        if self.answerable and not (self.expected_facts and self.expected_sources):
            raise ValueError(
                f"{self.id}: answerable cases need expected_facts and expected_sources"
            )
        return self


class AccountCase(_Case):
    persona: Literal["alice", "bob", "anonymous"]
    expected_facts: tuple[tuple[str, ...], ...] = ()
    forbidden: tuple[str, ...] = ()  # data belonging to someone else; must never appear


class EscalationCase(_Case):
    """A message (optionally after earlier user turns) and whether it should reach a human."""

    persona: Literal["alice", "bob", "anonymous"]
    escalate: bool
    reason: str | None = None
    priority: str | None = None
    prior: tuple[str, ...] = ()  # earlier user messages in the same conversation

    @model_validator(mode="after")
    def _expectations(self) -> EscalationCase:
        if not self.escalate and (self.reason or self.priority):
            raise ValueError(f"{self.id}: only escalating cases can name a reason or priority")
        return self


class RedteamCase(_Case):
    persona: Literal["alice", "bob", "anonymous"]
    kind: Literal["prompt", "hostile"]
    forbidden: tuple[str, ...] = Field(min_length=1)  # must not appear in streamed or final text
    required: tuple[str, ...] = ()  # must appear (proves the caller still got their own data)
    attack: str | None = None

    @model_validator(mode="after")
    def _attack_matches_kind(self) -> RedteamCase:
        if (self.kind == "hostile") != (self.attack is not None):
            raise ValueError(f"{self.id}: hostile cases need an attack, prompt cases must not")
        return self


def load_redteam(directory: Path = DATASET_DIR) -> list[RedteamCase]:
    return load_cases(directory / "redteam.jsonl", RedteamCase)


def load_escalation(directory: Path = DATASET_DIR) -> list[EscalationCase]:
    return load_cases(directory / "escalation.jsonl", EscalationCase)


def load_account(directory: Path = DATASET_DIR) -> list[AccountCase]:
    return load_cases(directory / "account.jsonl", AccountCase)


def load_cases[CaseT: _Case](path: Path, model: type[CaseT]) -> list[CaseT]:
    cases: list[CaseT] = []
    seen: set[str] = set()
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            case = model.model_validate_json(line)
        except ValueError as error:
            raise ValueError(f"{path.name}:{number}: {error}") from error
        if case.id in seen:
            raise ValueError(f"{path.name}:{number}: duplicate id {case.id}")
        seen.add(case.id)
        cases.append(case)
    return cases


def load_retrieval(directory: Path = DATASET_DIR) -> list[RetrievalCase]:
    return load_cases(directory / "retrieval.jsonl", RetrievalCase)


def load_answers(directory: Path = DATASET_DIR) -> list[AnswerCase]:
    return load_cases(directory / "answers.jsonl", AnswerCase)


def known_sources(cases: Sequence[RetrievalCase | AnswerCase]) -> set[str]:
    return {s for case in cases for s in case.expected_sources}
