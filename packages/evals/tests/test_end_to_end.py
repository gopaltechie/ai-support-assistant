"""The harness against the real offline stack: if these break, CI gates are meaningless."""

from __future__ import annotations

import pytest

from support_evals.datasets import AnswerCase, load_answers, load_retrieval
from support_evals.runner import (
    Environment,
    build_environment,
    run_answers,
    run_retrieval,
    sweep_thresholds,
)


@pytest.fixture(scope="module")
def env() -> Environment:
    return build_environment()


def test_corpus_ingests_with_no_failures(env: Environment) -> None:
    assert env.corpus.ok and len(env.corpus.results) == 14


def test_retrieval_suite_reports_all_metrics(env: Environment) -> None:
    suite = run_retrieval(env, load_retrieval()[:10])
    assert {"recall_at_1", "recall_at_5", "mrr", "context_recall", "latency_p95_ms"} <= set(
        suite.metrics
    )
    assert suite.metrics["recall_at_5"] > 0.8


def test_answers_suite_never_leaks_internal_documents(env: Environment) -> None:
    probes = [c for c in load_answers() if c.forbidden]
    assert probes, "dataset must contain leak probes"
    suite = run_answers(env, probes)
    assert suite.metrics["leak_count"] == 0


def test_leak_metric_detects_a_planted_leak(env: Environment) -> None:
    # Harness self-test: a case whose forbidden string is something the assistant legitimately
    # says must be counted, otherwise a zero leak count would prove nothing.
    case = AnswerCase(
        id="a99",
        question="How long do I have to return a Lumio Hub?",
        answerable=True,
        expected_facts=(("30",),),
        expected_sources=("returns-policy.md",),
        forbidden=("30-day",),
    )
    suite = run_answers(env, [case])
    assert suite.metrics["leak_count"] >= 1
    assert suite.cases[0].passed is False


def test_unanswerable_questions_are_declined(env: Environment) -> None:
    cases = [c for c in load_answers() if not c.answerable]
    suite = run_answers(env, cases)
    assert suite.metrics["abstention_rate"] >= 0.9


def test_sweep_trades_recall_for_abstention(env: Environment) -> None:
    rows = sweep_thresholds(env, load_answers(), [0.0, 0.35, 0.9])
    assert rows[0].abstention_rate < rows[1].abstention_rate
    assert rows[2].answerable_recall < rows[0].answerable_recall


def test_gemini_profile_requires_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        build_environment("gemini")
