"""Gemini adapters against a fake SDK client (no network, no key)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from google.genai import types

from support_assistant.adapters._retry import call_with_retry
from support_assistant.adapters.embeddings.gemini import GeminiEmbedder
from support_assistant.adapters.llm.gemini import GeminiLLM, to_contents, to_tools
from support_assistant.application.ports.llm import (
    ChatMessage,
    LLMDone,
    LLMRequest,
    TextDelta,
    ToolCall,
    ToolSpec,
    collect,
)
from support_assistant.domain.errors import UpstreamUnavailable


class ApiError(Exception):
    def __init__(self, code: int) -> None:
        super().__init__(f"status {code}")
        self.code = code


def chunk(*parts: types.Part, usage: tuple[int, int, int] | None = None) -> Any:
    meta = None
    if usage:
        meta = SimpleNamespace(
            prompt_token_count=usage[0],
            response_token_count=usage[1],
            thoughts_token_count=usage[2],
        )
    content = types.Content(role="model", parts=list(parts))
    return SimpleNamespace(candidates=[SimpleNamespace(content=content)], usage_metadata=meta)


class FakeModels:
    def __init__(self, *responses: Any) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def generate_content_stream(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        response = self._responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return iter(response)

    def embed_content(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        response = self._responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def llm_with(models: FakeModels) -> GeminiLLM:
    return GeminiLLM("key", "gemini-3.5-flash", client=SimpleNamespace(models=models))


REQUEST = LLMRequest("system", (ChatMessage("user", "hello"),))


def test_streams_text_and_usage_including_thinking_tokens() -> None:
    models = FakeModels(
        [chunk(types.Part(text="Hel")), chunk(types.Part(text="lo"), usage=(12, 3, 4))]
    )
    response = collect(llm_with(models).stream(REQUEST))
    assert response.text == "Hello"
    assert (response.usage.input_tokens, response.usage.output_tokens) == (12, 7)
    sent = models.calls[0]
    assert sent["model"] == "gemini-3.5-flash"
    assert sent["config"].system_instruction == "system"
    assert sent["config"].automatic_function_calling.disable is True


def test_thought_parts_are_not_shown_to_the_user() -> None:
    models = FakeModels(
        [chunk(types.Part(text="internal reasoning", thought=True), types.Part(text="Answer"))]
    )
    assert collect(llm_with(models).stream(REQUEST)).text == "Answer"


def test_function_call_is_returned_with_payload_preserving_signatures() -> None:
    call_part = types.Part(
        function_call=types.FunctionCall(name="search_docs", args={"query": "returns"}),
        thought_signature=b"sig",
    )
    models = FakeModels([chunk(call_part)])
    done = next(e for e in llm_with(models).stream(REQUEST) if isinstance(e, LLMDone))
    assert done.tool_calls[0].name == "search_docs"
    assert done.tool_calls[0].arguments == {"query": "returns"}
    assert done.provider_payload.parts[0].thought_signature == b"sig"


def test_history_replays_payload_and_groups_tool_results() -> None:
    payload = types.Content(
        role="model",
        parts=[
            types.Part(function_call=types.FunctionCall(name="a", args={}), thought_signature=b"s")
        ],
    )
    messages = [
        ChatMessage("user", "q"),
        ChatMessage("assistant", tool_calls=(ToolCall("1", "a", {}),), provider_payload=payload),
        ChatMessage("tool", "result a", tool_call_id="1", tool_name="a"),
        ChatMessage("tool", "result b", tool_call_id="2", tool_name="b"),
    ]
    contents = to_contents(messages)
    assert [c.role for c in contents] == ["user", "model", "user"]
    assert contents[1] is payload
    assert len(contents[2].parts) == 2  # both tool results in a single user turn


def test_assistant_without_payload_is_rebuilt_from_text_and_calls() -> None:
    contents = to_contents(
        [
            ChatMessage(
                "assistant", "thinking", tool_calls=(ToolCall("1", "search_docs", {"query": "x"}),)
            )
        ]
    )
    parts = contents[0].parts
    assert parts[0].text == "thinking" and parts[1].function_call.name == "search_docs"


def test_tools_use_json_schema_and_none_when_empty() -> None:
    spec = ToolSpec("search_docs", "Search", {"type": "object", "properties": {}})
    (tool,) = to_tools([spec])
    assert tool.function_declarations[0].parameters_json_schema == spec.parameters
    assert to_tools([]) is None


def test_transient_error_before_output_is_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("support_assistant.adapters.llm.gemini.time.sleep", lambda _: None)
    models = FakeModels(ApiError(503), [chunk(types.Part(text="ok"))])
    assert collect(llm_with(models).stream(REQUEST)).text == "ok"
    assert len(models.calls) == 2


def test_persistent_outage_becomes_upstream_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("support_assistant.adapters.llm.gemini.time.sleep", lambda _: None)
    models = FakeModels(ApiError(503), ApiError(503), ApiError(503))
    with pytest.raises(UpstreamUnavailable, match="unavailable"):
        collect(llm_with(models).stream(REQUEST))


def test_client_error_is_not_retried() -> None:
    models = FakeModels(ApiError(400))
    with pytest.raises(UpstreamUnavailable, match="rejected"):
        collect(llm_with(models).stream(REQUEST))
    assert len(models.calls) == 1


def test_error_after_text_started_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("support_assistant.adapters.llm.gemini.time.sleep", lambda _: None)

    def broken() -> Any:
        yield chunk(types.Part(text="partial"))
        raise ApiError(503)

    models = FakeModels(broken(), [chunk(types.Part(text="again"))])
    stream = llm_with(models).stream(REQUEST)
    assert isinstance(next(stream), TextDelta)
    with pytest.raises(UpstreamUnavailable):
        list(stream)
    assert len(models.calls) == 1  # the user already saw text; a retry would duplicate it


# --------------------------------------------------------------------------- embeddings
def embeddings_response(*vectors: list[float]) -> Any:
    return SimpleNamespace(embeddings=[SimpleNamespace(values=v) for v in vectors])


def test_embedder_normalises_and_sets_task_types() -> None:
    models = FakeModels(embeddings_response([3.0, 4.0]), embeddings_response([0.0, 2.0]))
    embedder = GeminiEmbedder(
        "key", "gemini-embedding-001", 2, client=SimpleNamespace(models=models)
    )
    (doc,) = embedder.embed_documents(["a"])
    query = embedder.embed_query("b")
    assert doc == pytest.approx((0.6, 0.8)) and query == pytest.approx((0.0, 1.0))
    assert models.calls[0]["config"].task_type == "RETRIEVAL_DOCUMENT"
    assert models.calls[1]["config"].task_type == "RETRIEVAL_QUERY"
    assert models.calls[0]["config"].output_dimensionality == 2


def test_embedder_batches_large_inputs() -> None:
    models = FakeModels(
        embeddings_response(*[[1.0, 0.0]] * 100), embeddings_response(*[[0.0, 1.0]] * 20)
    )
    embedder = GeminiEmbedder("key", dim=2, client=SimpleNamespace(models=models))
    assert len(embedder.embed_documents([f"t{i}" for i in range(120)])) == 120
    assert [len(c["contents"]) for c in models.calls] == [100, 20]


def test_retry_helper_stops_on_non_transient_and_backs_off() -> None:
    sleeps: list[float] = []
    attempts = {"n": 0}

    def flaky() -> str:
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise ApiError(429)
        return "ok"

    assert call_with_retry(flaky, sleep=sleeps.append) == "ok"
    assert sleeps == [0.5, 1.0]
