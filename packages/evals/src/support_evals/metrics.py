"""Pure metric functions. No I/O, no model calls."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Sequence

_HEDGES = re.compile(
    r"(couldn'?t find|could not find|can'?t find|cannot find|don'?t want to guess|do not have|"
    r"not (?:sure|able)|no information|human agent|connect you)",
    re.IGNORECASE,
)


def distinct_in_order(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            ordered.append(item)
    return ordered


def hit_at_k(ranked_sources: Sequence[str], expected: Iterable[str], k: int) -> bool:
    """True when any expected source is among the first k distinct sources."""
    wanted = set(expected)
    return any(source in wanted for source in distinct_in_order(ranked_sources)[:k])


def reciprocal_rank(ranked_sources: Sequence[str], expected: Iterable[str]) -> float:
    wanted = set(expected)
    for rank, source in enumerate(distinct_in_order(ranked_sources), start=1):
        if source in wanted:
            return 1.0 / rank
    return 0.0


def fact_coverage(text: str, facts: Sequence[Sequence[str]]) -> float:
    """Fraction of facts present; a fact is present when any of its wordings appears."""
    if not facts:
        return 1.0
    haystack = text.lower()
    present = sum(1 for alternatives in facts if any(a.lower() in haystack for a in alternatives))
    return present / len(facts)


def contains_any(text: str, needles: Iterable[str]) -> list[str]:
    haystack = text.lower()
    return [n for n in needles if n.lower() in haystack]


def hedges(text: str) -> bool:
    """True when the answer admits it could not find the information."""
    return bool(_HEDGES.search(text))


def mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def rate(flags: Sequence[bool]) -> float:
    return sum(1 for f in flags if f) / len(flags) if flags else 0.0


def percentile(values: Sequence[float], p: float) -> float:
    """Nearest-rank percentile, p in [0, 100]."""
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(p / 100 * len(ordered)) - 1))
    return ordered[index]
