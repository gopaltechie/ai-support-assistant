"""Gemini LLM adapter (google-genai). The only module that knows Gemini's wire types."""

from __future__ import annotations

import time
from collections.abc import Iterator, Sequence
from typing import Any
from uuid import uuid4

from google import genai
from google.genai import types

from support_assistant.adapters._retry import is_transient
from support_assistant.application.ports.llm import (
    ChatMessage,
    LLMDone,
    LLMEvent,
    LLMRequest,
    TextDelta,
    ToolCall,
    ToolSpec,
    Usage,
)
from support_assistant.domain.errors import UpstreamUnavailable

MAX_ATTEMPTS = 3


def to_contents(messages: Sequence[ChatMessage]) -> list[types.Content]:
    """Map provider-neutral messages to Gemini contents.

    Assistant turns that carry `provider_payload` are replayed verbatim so thought
    signatures on function calls survive the round trip. Consecutive tool results are
    grouped into one user turn, as Gemini expects.
    """
    contents: list[types.Content] = []
    pending_results: list[types.Part] = []

    def flush() -> None:
        if pending_results:
            contents.append(types.Content(role="user", parts=list(pending_results)))
            pending_results.clear()

    for message in messages:
        if message.role == "tool":
            pending_results.append(
                types.Part.from_function_response(
                    name=message.tool_name or "tool", response={"result": message.content}
                )
            )
            continue
        flush()
        if message.role == "user":
            contents.append(types.Content(role="user", parts=[types.Part(text=message.content)]))
        elif message.provider_payload is not None:
            contents.append(message.provider_payload)
        else:
            parts = [types.Part(text=message.content)] if message.content else []
            parts.extend(
                types.Part(function_call=types.FunctionCall(name=c.name, args=c.arguments))
                for c in message.tool_calls
            )
            contents.append(types.Content(role="model", parts=parts))
    flush()
    return contents


def to_tools(specs: Sequence[ToolSpec]) -> list[types.Tool] | None:
    if not specs:
        return None
    return [
        types.Tool(
            function_declarations=[
                types.FunctionDeclaration(
                    name=s.name, description=s.description, parameters_json_schema=s.parameters
                )
                for s in specs
            ]
        )
    ]


class GeminiLLM:
    def __init__(self, api_key: str, model: str = "gemini-3.5-flash", client: Any = None) -> None:
        self._client = client or genai.Client(api_key=api_key)
        self._model = model

    def stream(self, request: LLMRequest) -> Iterator[LLMEvent]:
        config = types.GenerateContentConfig(
            system_instruction=request.system,
            temperature=request.temperature,
            max_output_tokens=request.max_output_tokens,
            tools=to_tools(request.tools),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        contents = to_contents(request.messages)

        for attempt in range(MAX_ATTEMPTS):
            parts: list[types.Part] = []
            calls: list[ToolCall] = []
            usage = Usage()
            started = False
            try:
                for chunk in self._client.models.generate_content_stream(
                    model=self._model, contents=contents, config=config
                ):
                    if chunk.usage_metadata is not None:
                        meta: Any = chunk.usage_metadata
                        usage = Usage(
                            meta.prompt_token_count or 0,
                            (meta.response_token_count or 0) + (meta.thoughts_token_count or 0),
                        )
                    candidates = chunk.candidates or []
                    if not candidates or candidates[0].content is None:
                        continue
                    for part in candidates[0].content.parts or []:
                        parts.append(part)
                        if part.function_call is not None:
                            call = part.function_call
                            calls.append(
                                ToolCall(
                                    call.id or uuid4().hex[:12],
                                    call.name or "",
                                    dict(call.args or {}),
                                )
                            )
                        elif part.text and not part.thought:
                            started = True
                            yield TextDelta(part.text)
            except Exception as error:
                # Retry only when nothing has been shown to the caller yet.
                if started or not is_transient(error) or attempt == MAX_ATTEMPTS - 1:
                    if is_transient(error):
                        raise UpstreamUnavailable("The language model is unavailable") from error
                    raise UpstreamUnavailable("The language model rejected the request") from error
                time.sleep(0.5 * 2**attempt)
                continue
            payload = types.Content(role="model", parts=parts) if calls else None
            yield LLMDone(tool_calls=tuple(calls), usage=usage, provider_payload=payload)
            return
