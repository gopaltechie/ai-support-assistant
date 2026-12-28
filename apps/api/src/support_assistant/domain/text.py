"""Deterministic text normalisation shared by chunking, lexical scoring and offline adapters."""

from __future__ import annotations

import itertools
import re

_WORD = re.compile(r"[a-z0-9]+")

_STOPWORD_TEXT = """
a about above after again all also am an and any are as at be because been before being below
between both but by can cannot could did do does doing down during each few for from further had
has have having he her here hers him his how i if in into is it its just me more most my myself
no nor not of off on once only or other our out over own please same she should so some such
than that the their them then there these they this those through to too under until up us very
was we were what when where which while who whom why will with would you your yours yourself
tell want need know get got let ok hi hello thanks thank long much many
"""
STOPWORDS: frozenset[str] = frozenset(_STOPWORD_TEXT.split())


def normalize_token(token: str) -> str:
    """Light, dependency-free stemming: plurals, -ing and -ed, with doubled-consonant repair."""
    if len(token) > 4 and token.endswith("ies"):
        token = token[:-3] + "y"
    elif len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        token = token[:-1]
    for suffix in ("ing", "ed"):
        if len(token) > len(suffix) + 2 and token.endswith(suffix):
            token = token[: -len(suffix)]
            if len(token) > 2 and token[-1] == token[-2] and token[-1] not in "lsz":
                token = token[:-1]
            break
    if len(token) > 4 and token.endswith("e"):
        token = token[:-1]
    return token


def words(text: str) -> list[str]:
    """Lower-cased alphanumeric words, stopwords kept."""
    return _WORD.findall(text.lower())


def content_tokens(text: str) -> list[str]:
    """Normalised tokens with stopwords removed."""
    return [normalize_token(w) for w in words(text) if w not in STOPWORDS]


def bigrams(tokens: list[str]) -> list[tuple[str, str]]:
    return list(itertools.pairwise(tokens))


def estimate_tokens(text: str) -> int:
    """Cheap token estimate (about four characters per token)."""
    return max(1, len(text) // 4)
