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
