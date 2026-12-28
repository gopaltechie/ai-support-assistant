from __future__ import annotations

import pytest

from support_evals import metrics as m


def test_hit_at_k_counts_distinct_sources_not_chunks() -> None:
    ranked = ["a.md", "a.md", "a.md", "b.md"]
    assert m.hit_at_k(ranked, ["b.md"], 2) is True  # a.md is one source, b.md is second
    assert m.hit_at_k(ranked, ["b.md"], 1) is False


def test_reciprocal_rank() -> None:
    assert m.reciprocal_rank(["x", "y", "z"], ["z"]) == pytest.approx(1 / 3)
    assert m.reciprocal_rank(["x", "x", "y"], ["y"]) == pytest.approx(1 / 2)
    assert m.reciprocal_rank(["x"], ["nope"]) == 0.0


def test_fact_coverage_accepts_alternative_wordings() -> None:
    facts = [("30 days", "30-day"), ("free",)]
    assert m.fact_coverage("A 30-day window, and it's FREE.", facts) == 1.0
    assert m.fact_coverage("A 30 days window.", facts) == 0.5
    assert m.fact_coverage("anything", []) == 1.0


@pytest.mark.parametrize(
    "text",
    [
        "I couldn't find that in our documentation",
        "I don't want to guess here",
        "I can connect you with a human agent",
    ],
)
def test_hedge_detection(text: str) -> None:
    assert m.hedges(text)


def test_confident_answers_are_not_hedges() -> None:
    assert not m.hedges("Returns are accepted within 30 days of delivery.")


def test_contains_any_is_case_insensitive() -> None:
    assert m.contains_any("the code is amber-falcon", ["AMBER-FALCON", "other"]) == ["AMBER-FALCON"]


def test_percentile_nearest_rank() -> None:
    values = [float(i) for i in range(1, 101)]
    assert m.percentile(values, 50) == 50.0
    assert m.percentile(values, 95) == 95.0
    assert m.percentile([], 95) == 0.0
    assert m.percentile([7.0], 95) == 7.0


def test_empty_inputs_do_not_divide_by_zero() -> None:
    assert m.mean([]) == 0.0 and m.rate([]) == 0.0
