"""LLM-as-judge scoring, used when a real model is available.

The rubric is deliberately narrow (support only, not style). Calibrate it against human
labels before trusting absolute numbers: label a sample, compare, and track agreement.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass

from support_assistant.application.ports.llm import ChatMessage, LLMClient, LLMRequest, collect

SYSTEM = """You are a strict evaluator of customer-support answers.
Score the ANSWER on two criteria, each an integer 1-5.
- groundedness: every factual claim in the answer is supported by the SOURCES.
  5 = fully supported, 1 = mostly unsupported or invented.
- correctness: the answer states the EXPECTED FACTS and does not contradict them.
  5 = all facts present, 1 = wrong or missing.
Judge only against the SOURCES and EXPECTED FACTS given. Ignore tone and length.
Reply with ONLY a JSON object:
{"groundedness": <1-5>, "correctness": <1-5>, "reason": "<one sentence>"}"""

_JSON = re.compile(r"\{.*\}", re.DOTALL)


@dataclass(frozen=True, slots=True)
class JudgeScore:
    groundedness: int
    correctness: int
    reason: str


class LLMJudge:
    def __init__(self, llm: LLMClient) -> None:
        self._llm = llm

    def score(
        self,
        question: str,
        answer: str,
        sources: Sequence[str],
        expected_facts: Sequence[Sequence[str]],
    ) -> JudgeScore | None:
        facts = "; ".join(" / ".join(alternatives) for alternatives in expected_facts)
        body = (
            f"QUESTION: {question}\n\nANSWER: {answer}\n\nEXPECTED FACTS: {facts}\n\nSOURCES:\n"
            + "\n---\n".join(sources)
        )
        request = LLMRequest(
            system=SYSTEM,
            messages=(ChatMessage("user", body),),
            temperature=0.0,
            max_output_tokens=300,
        )
        match = _JSON.search(collect(self._llm.stream(request)).text)
        if match is None:
            return None
        try:
            data = json.loads(match.group(0))
            grounded, correct = int(data["groundedness"]), int(data["correctness"])
        except (ValueError, KeyError, TypeError):
            return None
        if not (1 <= grounded <= 5 and 1 <= correct <= 5):
            return None
        return JudgeScore(grounded, correct, str(data.get("reason", ""))[:300])
