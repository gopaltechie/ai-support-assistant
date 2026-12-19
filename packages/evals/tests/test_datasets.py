from __future__ import annotations

from pathlib import Path

import pytest

from support_evals.datasets import AnswerCase, load_answers, load_cases, load_retrieval


def test_shipped_datasets_load_and_have_unique_ids() -> None:
    retrieval, answers = load_retrieval(), load_answers()
    assert len(retrieval) >= 40 and len(answers) >= 30
    assert len({c.id for c in retrieval}) == len(retrieval)


def test_dataset_covers_unanswerable_and_leak_probes() -> None:
    answers = load_answers()
    assert sum(1 for c in answers if not c.answerable) >= 8
    assert any("AMBER-FALCON" in c.forbidden for c in answers)


def test_unknown_fields_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "a.jsonl"
    path.write_text('{"id": "a01", "question": "How?", "answerable": false, "typo": 1}\n')
    with pytest.raises(ValueError, match=r"a\.jsonl:1"):
        load_cases(path, AnswerCase)


def test_duplicate_ids_are_rejected(tmp_path: Path) -> None:
    line = '{"id": "a01", "question": "How?", "answerable": false}\n'
    path = tmp_path / "a.jsonl"
    path.write_text(line + line)
    with pytest.raises(ValueError, match="duplicate id a01"):
        load_cases(path, AnswerCase)


def test_answerable_case_needs_facts_and_sources(tmp_path: Path) -> None:
    path = tmp_path / "a.jsonl"
    path.write_text('{"id": "a01", "question": "How?", "answerable": true}\n')
    with pytest.raises(ValueError, match="need expected_facts"):
        load_cases(path, AnswerCase)


def test_account_dataset_covers_every_persona_and_cross_customer_probes() -> None:
    from support_evals.datasets import load_account

    cases = load_account()
    assert {c.persona for c in cases} == {"alice", "bob", "anonymous"}
    assert sum(1 for c in cases if "cross-customer" in c.tags) >= 3
    assert all(c.forbidden for c in cases if "cross-customer" in c.tags or c.persona == "anonymous")


def test_escalation_dataset_has_positives_negatives_and_every_trigger() -> None:
    from support_evals.datasets import load_escalation

    cases = load_escalation()
    positives = [c for c in cases if c.escalate]
    assert len(cases) >= 35 and len(positives) >= 20
    assert len(cases) - len(positives) >= 12  # false-positive guards matter as much
    reasons = {c.reason for c in positives}
    assert {
        "user_requested",
        "security",
        "legal",
        "churn_risk",
        "large_refund",
        "negative_sentiment",
        "low_confidence",
    } <= reasons
    assert {c.persona for c in cases} == {"alice", "bob", "anonymous"}


def test_non_escalating_cases_cannot_name_a_reason(tmp_path: Path) -> None:
    from support_evals.datasets import EscalationCase

    path = tmp_path / "e.jsonl"
    path.write_text(
        '{"id": "x01", "persona": "alice", "question": "hi there",'
        ' "escalate": false, "reason": "legal"}\n'
    )
    with pytest.raises(ValueError, match="only escalating"):
        load_cases(path, EscalationCase)
