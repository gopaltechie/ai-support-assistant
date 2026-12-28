from __future__ import annotations

from collections.abc import Iterator

from support_assistant.application.ports.llm import LLMDone, LLMEvent, LLMRequest, TextDelta, Usage

from support_evals.judge import LLMJudge


class Canned:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.last_request: LLMRequest | None = None

    def stream(self, request: LLMRequest) -> Iterator[LLMEvent]:
        self.last_request = request
        yield TextDelta(self.reply)
        yield LLMDone(usage=Usage(1, 1))


def score(reply: str):  # type: ignore[no-untyped-def]
    return LLMJudge(Canned(reply)).score("q", "a", ["source"], [("fact",)])


def test_parses_json_even_when_wrapped_in_prose() -> None:
    result = score('Sure! {"groundedness": 5, "correctness": 4, "reason": "ok"} done')
    assert result is not None and (result.groundedness, result.correctness) == (5, 4)


def test_unparseable_or_out_of_range_scores_are_none_not_zero() -> None:
    assert score("no json here") is None
    assert score('{"groundedness": 9, "correctness": 4}') is None
    assert score('{"groundedness": "high", "correctness": 4}') is None
    assert score('{"correctness": 4}') is None


def test_judge_sees_sources_and_expected_facts_and_runs_cold() -> None:
    llm = Canned('{"groundedness": 5, "correctness": 5, "reason": ""}')
    LLMJudge(llm).score("How long?", "30 days", ["Returns within 30 days"], [("30 days", "30-day")])
    assert llm.last_request is not None
    body = llm.last_request.messages[0].content
    assert "Returns within 30 days" in body and "30 days / 30-day" in body
    assert llm.last_request.temperature == 0.0
