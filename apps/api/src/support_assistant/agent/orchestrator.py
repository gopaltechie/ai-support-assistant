"""The agent loop: LLM turns interleaved with tool calls, with citations and a trace."""

from __future__ import annotations

import re
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field

from support_assistant.agent.prompt_library import Prompt, render_system_prompt
from support_assistant.agent.tools import CitationLedger, ToolOutcome, ToolRegistry
from support_assistant.application.context import RequestContext
from support_assistant.application.guardrails import OutputGuard
from support_assistant.application.ports.llm import (
    ChatMessage,
    LLMClient,
    LLMDone,
    LLMRequest,
    TextDelta,
    ToolCall,
    Usage,
)
from support_assistant.domain.documents import Citation
from support_assistant.domain.errors import DomainError, UpstreamUnavailable
from support_assistant.observability.logging import get_logger

_CITATION = re.compile(r"\[(\d{1,2})\]")
_log = get_logger(__name__)

FALLBACK_TEXT = (
    "I wasn't able to complete that request. I can connect you with a human agent who can help."
)


@dataclass(frozen=True, slots=True)
class AgentSettings:
    max_steps: int = 4
    temperature: float = 0.2
    max_output_tokens: int = 1024
    company_name: str = "Lumio Home"


@dataclass(frozen=True, slots=True)
class TraceStep:
    kind: str  # "llm" | "tool"
    name: str
    duration_ms: float
    ok: bool = True
    detail: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class AgentResult:
    text: str
    citations: tuple[Citation, ...]
    usage: Usage
    trace: tuple[TraceStep, ...]
    tools_used: tuple[str, ...]
    grounded: bool  # the answer cites at least one document
    abstained: bool  # a search found nothing relevant and no citation was used
    failed: bool = False
    evidence: tuple[str, ...] = ()  # full text of every chunk the model was shown
    redactions: tuple[str, ...] = ()  # kinds of sensitive values removed from the output


@dataclass(frozen=True, slots=True)
class StatusEvent:
    text: str


@dataclass(frozen=True, slots=True)
class TokenEvent:
    text: str


@dataclass(frozen=True, slots=True)
class ResetEvent:
    """Text streamed so far was a preamble to a tool call; clients should discard it."""


@dataclass(frozen=True, slots=True)
class FinalEvent:
    result: AgentResult


AgentEvent = StatusEvent | TokenEvent | ResetEvent | FinalEvent


class Orchestrator:
    def __init__(
        self,
        llm: LLMClient,
        tools: ToolRegistry,
        prompt: Prompt,
        settings: AgentSettings | None = None,
    ) -> None:
        self._llm = llm
        self._tools = tools
        self._prompt = prompt
        self._settings = settings or AgentSettings()

    def run(
        self, ctx: RequestContext, history: Sequence[ChatMessage], user_text: str
    ) -> Iterator[AgentEvent]:
        cfg = self._settings
        system = render_system_prompt(
            self._prompt, company=cfg.company_name, verified=ctx.is_verified
        )
        messages: list[ChatMessage] = [*history, ChatMessage("user", user_text)]
        ledger = CitationLedger()
        trace: list[TraceStep] = []
        tools_used: list[str] = []
        usage = Usage()
        # Everything the model may legitimately repeat: the conversation and tool results.
        shown = [*(m.content for m in history), user_text]
        redactions: list[str] = []

        for _ in range(cfg.max_steps):
            guard = OutputGuard("\n".join(shown))
            stream_guard = guard.stream()
            request = LLMRequest(
                system=system,
                messages=tuple(messages),
                tools=self._tools.specs_for(ctx),
                temperature=cfg.temperature,
                max_output_tokens=cfg.max_output_tokens,
            )
            text_parts: list[str] = []
            done = LLMDone()
            started = time.perf_counter()
            try:
                for event in self._llm.stream(request):
                    if isinstance(event, TextDelta):
                        text_parts.append(event.text)
                        if safe := stream_guard.feed(event.text):
                            yield TokenEvent(safe)
                    else:
                        done = event
                if tail := stream_guard.flush():
                    yield TokenEvent(tail)
                redactions.extend(stream_guard.kinds)
            except UpstreamUnavailable as error:
                trace.append(TraceStep("llm", "generate", _ms(started), ok=False))
                _log.warning("llm_unavailable", error=error.message)
                yield FinalEvent(
                    AgentResult(
                        FALLBACK_TEXT,
                        (),
                        usage,
                        tuple(trace),
                        tuple(tools_used),
                        False,
                        False,
                        True,
                    )
                )
                return
            usage = usage + done.usage
            trace.append(
                TraceStep(
                    "llm",
                    "generate",
                    _ms(started),
                    detail={
                        "input_tokens": done.usage.input_tokens,
                        "output_tokens": done.usage.output_tokens,
                        "tool_calls": len(done.tool_calls),
                    },
                )
            )
            text = "".join(text_parts)

            if not done.tool_calls:
                yield FinalEvent(
                    self._finish(text, ledger, usage, trace, tools_used, guard, redactions)
                )
                return

            if text:
                yield ResetEvent()
            messages.append(
                ChatMessage(
                    "assistant",
                    content=text,
                    tool_calls=done.tool_calls,
                    provider_payload=done.provider_payload,
                )
            )
            for call in done.tool_calls:
                tool = self._tools.get(ctx, call.name)
                if tool is not None:
                    yield StatusEvent(tool.status_text)
                outcome, step = self._run_tool(ctx, call, ledger)
                trace.append(step)
                tools_used.append(call.name)
                shown.append(outcome.content)
                messages.append(
                    ChatMessage("tool", outcome.content, tool_call_id=call.id, tool_name=call.name)
                )

        yield FinalEvent(
            AgentResult(
                FALLBACK_TEXT, (), usage, tuple(trace), tuple(tools_used), False, False, True
            )
        )

    def _run_tool(
        self, ctx: RequestContext, call: ToolCall, ledger: CitationLedger
    ) -> tuple[ToolOutcome, TraceStep]:
        started = time.perf_counter()
        tool = self._tools.get(ctx, call.name)
        if tool is None:
            # Also the answer to an anonymous caller (or a hijacked model) asking for account tools.
            outcome = ToolOutcome(f"Unknown tool '{call.name}'.", ok=False)
        else:
            try:
                outcome = tool.run(ctx, call.arguments, ledger)
            except DomainError as error:
                outcome = ToolOutcome(f"TOOL_ERROR: {error.message}", ok=False)
            except Exception as error:
                _log.error("tool_failed", tool=call.name, error=type(error).__name__)
                outcome = ToolOutcome(
                    "TOOL_ERROR: the lookup failed. Offer a human agent instead.", ok=False
                )
        step = TraceStep("tool", call.name, _ms(started), outcome.ok, dict(outcome.detail))
        return outcome, step

    @staticmethod
    def _finish(
        text: str,
        ledger: CitationLedger,
        usage: Usage,
        trace: list[TraceStep],
        tools_used: list[str],
        guard: OutputGuard,
        streamed_redactions: list[str],
    ) -> AgentResult:
        redacted = guard.redact(text)
        text = redacted.text
        used: list[int] = []
        for match in _CITATION.finditer(text):
            index = int(match.group(1))
            if ledger.citation(index) is not None and index not in used:
                used.append(index)
        cleaned = _CITATION.sub(
            lambda m: m.group(0) if ledger.citation(int(m.group(1))) else "", text
        ).strip()
        citations = tuple(c for i in used if (c := ledger.citation(i)) is not None)
        return AgentResult(
            text=cleaned,
            citations=citations,
            usage=usage,
            trace=tuple(trace),
            tools_used=tuple(tools_used),
            grounded=bool(citations),
            abstained=ledger.empty_searches > 0 and not citations,
            evidence=ledger.texts(),
            redactions=tuple(dict.fromkeys([*streamed_redactions, *redacted.kinds])),
        )


def _ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 1)
