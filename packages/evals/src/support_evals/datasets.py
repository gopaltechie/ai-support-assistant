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
