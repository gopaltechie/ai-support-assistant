"""Provider-neutral LLM port (ADR 0005)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

Role = Literal["user", "assistant", "tool"]


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema object


@dataclass(frozen=True, slots=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ChatMessage:
    role: Role
    content: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None
    tool_name: str | None = None
    # Opaque provider state that must be echoed back (e.g. Gemini thought signatures).
    provider_payload: Any = None


@dataclass(frozen=True, slots=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.input_tokens + other.input_tokens, self.output_tokens + other.output_tokens
        )


@dataclass(frozen=True, slots=True)
class LLMRequest:
    system: str
    messages: tuple[ChatMessage, ...]
    tools: tuple[ToolSpec, ...] = ()
    temperature: float = 0.2
    max_output_tokens: int = 1024


@dataclass(frozen=True, slots=True)
class TextDelta:
    text: str


@dataclass(frozen=True, slots=True)
class LLMDone:
    tool_calls: tuple[ToolCall, ...] = ()
    usage: Usage = field(default_factory=Usage)
    provider_payload: Any = None


LLMEvent = TextDelta | LLMDone


class LLMClient(Protocol):
    def stream(self, request: LLMRequest) -> Iterator[LLMEvent]:
        """Yield text deltas, then exactly one `LLMDone` as the final event."""
        ...


@dataclass(frozen=True, slots=True)
class LLMResponse:
    text: str
    tool_calls: tuple[ToolCall, ...]
    usage: Usage
    provider_payload: Any = None


def collect(events: Iterator[LLMEvent]) -> LLMResponse:
    """Drain a stream into a single response."""
    parts: list[str] = []
    done = LLMDone()
    for event in events:
        if isinstance(event, TextDelta):
            parts.append(event.text)
        else:
            done = event
    return LLMResponse("".join(parts), done.tool_calls, done.usage, done.provider_payload)
