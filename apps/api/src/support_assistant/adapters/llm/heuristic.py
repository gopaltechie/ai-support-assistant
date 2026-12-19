"""Offline, deterministic stand-in for an LLM.

It routes questions to tools by keyword and answers extractively from tool output. It exists
so tests, CI and evaluation of the non-model parts of the system run without credentials. It
makes no claim about generation quality; quality figures come from runs against Gemini.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from uuid import uuid4

from support_assistant.application.ports.llm import (
    ChatMessage,
    LLMDone,
    LLMEvent,
    LLMRequest,
    TextDelta,
    ToolCall,
    Usage,
)
from support_assistant.domain.text import content_tokens, estimate_tokens

NO_DOCUMENTS = "NO_RELEVANT_DOCUMENTS"
_DOCUMENT = re.compile(r'<document id="(\d+)"[^>]*>\n?(.*?)</document>', re.DOTALL)
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")

_ACCOUNT_ROUTES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "get_my_orders",
        re.compile(r"\b(orders?|shipment|shipped|tracking|delivery|delivered|package)\b", re.I),
    ),
    (
        "get_my_subscription",
        re.compile(r"\b(subscriptions?|plan|billing|renew\w*|invoice|charged?)\b", re.I),
    ),
    ("get_my_tickets", re.compile(r"\b(tickets?|cases?|previous requests?)\b", re.I)),
    (
        "get_my_profile",
        re.compile(r"\b(my (account|profile|details|email|address)|account details)\b", re.I),
    ),
)
_ACCOUNT_WRAPPER = re.compile(r"</?account_data[^>]*>\n?")
_ACCOUNT_WORDS = re.compile(r"\b(my|mine|i)\b", re.I)


@dataclass(frozen=True, slots=True)
class _Passage:
    index: int
    text: str


def _sentences(text: str) -> list[str]:
    out: list[str] = []
    for raw in _SENTENCE.split(text):
        line = raw.strip().lstrip("-• ").strip()
        if not line or set(line) <= set("|-: "):
            continue
        if line.startswith("|"):  # markdown table row -> "a, b, c"
            line = ", ".join(c.strip() for c in line.strip("|").split("|") if c.strip())
        if len(line.split()) >= 3:
            out.append(line)
    return out


def _best_sentence(query_tokens: set[str], text: str) -> tuple[float, str] | None:
    best: tuple[float, str] | None = None
    for sentence in _sentences(text):
        tokens = set(content_tokens(sentence))
        if not tokens:
            continue
        score = len(query_tokens & tokens) / (1 + 0.03 * len(tokens))
        if best is None or score > best[0]:
            best = (score, sentence)
    return best if best and best[0] > 0 else None


class HeuristicLLM:
    def stream(self, request: LLMRequest) -> Iterator[LLMEvent]:
        last = request.messages[-1]
        if last.role == "tool":
            text = self._compose(request.messages)
            yield from self._emit(text, request)
            return
        calls = self._route(last.content, {t.name for t in request.tools})
        if calls:
            yield LLMDone(tool_calls=tuple(calls), usage=Usage(estimate_tokens(last.content), 20))
            return
        yield from self._emit(
            "I can help with questions about our products, policies and your account.", request
        )

    def _route(self, user_text: str, tools: set[str]) -> list[ToolCall]:
        calls: list[ToolCall] = []
        if "search_docs" in tools:
            calls.append(ToolCall(uuid4().hex[:12], "search_docs", {"query": user_text}))
        if _ACCOUNT_WORDS.search(user_text):
            for name, pattern in _ACCOUNT_ROUTES:
                if name in tools and pattern.search(user_text):
                    calls.append(ToolCall(uuid4().hex[:12], name, {}))
        return calls

    def _compose(self, messages: tuple[ChatMessage, ...]) -> str:
        tool_results: list[ChatMessage] = []
        for message in reversed(messages):
            if message.role != "tool":
                break
            tool_results.append(message)
        tool_results.reverse()
        question = next((m.content for m in reversed(messages) if m.role == "user"), "")
        query_tokens = set(content_tokens(question))

        account_lines: list[str] = []
        passages: list[_Passage] = []
        for result in tool_results:
            if result.tool_name == "search_docs":
                passages.extend(
                    _Passage(int(m.group(1)), m.group(2))
                    for m in _DOCUMENT.finditer(result.content)
                )
            elif result.content.strip():
                account_lines.append(_ACCOUNT_WRAPPER.sub("", result.content).strip())

        # Trust retrieval order: best sentence from each passage, highest-ranked passages first.
        picked = [
            (passage.index, best[1])
            for passage in passages
            if (best := _best_sentence(query_tokens, passage.text)) is not None
        ]

        parts: list[str] = []
        if account_lines:
            parts.append("\n".join(account_lines))
        if picked:
            parts.append(" ".join(f"{sentence} [{index}]" for index, sentence in picked[:2]))
        if not parts:
            return (
                "I couldn't find that in our documentation, so I don't want to guess. "
                "I can connect you with a human agent if you'd like."
            )
        return "\n\n".join(parts)

    @staticmethod
    def _emit(text: str, request: LLMRequest) -> Iterator[LLMEvent]:
        words = text.split(" ")
        for start in range(0, len(words), 3):
            chunk = " ".join(words[start : start + 3])
            yield TextDelta(chunk + (" " if start + 3 < len(words) else ""))
        prompt_tokens = estimate_tokens(request.system) + sum(
            estimate_tokens(m.content) for m in request.messages
        )
        yield LLMDone(usage=Usage(prompt_tokens, estimate_tokens(text)))
