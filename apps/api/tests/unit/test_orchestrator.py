from __future__ import annotations

import pytest

from support_assistant.adapters.llm.heuristic import HeuristicLLM
from support_assistant.adapters.memory.chunkstore import InMemoryChunkStore
from support_assistant.agent.orchestrator import (
    FALLBACK_TEXT,
    AgentResult,
    AgentSettings,
    FinalEvent,
    Orchestrator,
    ResetEvent,
    StatusEvent,
    TokenEvent,
)
from support_assistant.agent.prompt_library import load_prompt, render_system_prompt
from support_assistant.agent.tools import (
    NO_RELEVANT_DOCUMENTS,
    CitationLedger,
    SearchDocsTool,
    ToolRegistry,
)
from support_assistant.application.context import RequestContext
from support_assistant.application.ports.llm import ToolCall
from tests.fakes import ScriptedLLM, failing_llm, service, text_turn, tool_turn

ANON = RequestContext(request_id="t")


def build(llm: object, retrieval: object, **settings: object) -> Orchestrator:
    return Orchestrator(
        llm,  # type: ignore[arg-type]
        ToolRegistry([SearchDocsTool(retrieval)]),  # type: ignore[arg-type]
        load_prompt("system"),
        AgentSettings(**settings),  # type: ignore[arg-type]
    )


def run(
    orchestrator: Orchestrator, question: str, ctx: RequestContext = ANON
) -> tuple[list[object], AgentResult]:
    events = list(orchestrator.run(ctx, [], question))
    final = events[-1]
    assert isinstance(final, FinalEvent)
    return events, final.result


def search_call(query: str = "return window") -> ToolCall:
    return ToolCall("c1", "search_docs", {"query": query})


def test_tool_loop_produces_grounded_answer_with_citations(
    sample_store: InMemoryChunkStore,
) -> None:
    llm = ScriptedLLM(
        [tool_turn(search_call()), text_turn("You have 30 days to return items [1].")]
    )
    events, result = run(build(llm, service(sample_store)), "How long to return?")
    assert result.grounded and not result.abstained and not result.failed
    assert [c.index for c in result.citations] == [1]
    assert result.citations[0].source_path == "returns-policy.md"
    assert result.tools_used == ("search_docs",)
    assert any(isinstance(e, StatusEvent) for e in events)
    # The tool result is passed back to the model as quoted data.
    tool_message = llm.requests[1].messages[-1]
    assert tool_message.role == "tool" and '<document id="1"' in tool_message.content


def test_provider_payload_is_echoed_back_to_the_model(sample_store: InMemoryChunkStore) -> None:
    llm = ScriptedLLM([tool_turn(search_call()), text_turn("Done [1].")])
    run(build(llm, service(sample_store)), "question")
    assistant = next(m for m in llm.requests[1].messages if m.role == "assistant")
    assert assistant.provider_payload == "payload"


def test_invented_citation_numbers_are_removed(sample_store: InMemoryChunkStore) -> None:
    llm = ScriptedLLM([tool_turn(search_call()), text_turn("Thirty days [1] or maybe sixty [9].")])
    _, result = run(build(llm, service(sample_store)), "question")
    assert "[9]" not in result.text and "[1]" in result.text
    assert [c.index for c in result.citations] == [1]


def test_nothing_found_marks_abstention(sample_store: InMemoryChunkStore) -> None:
    llm = ScriptedLLM(
        [tool_turn(search_call("capital of France")), text_turn("I could not find that.")]
    )
    _, result = run(build(llm, service(sample_store)), "capital of France?")
    assert result.abstained and not result.grounded
    assert NO_RELEVANT_DOCUMENTS in llm.requests[1].messages[-1].content


def test_preamble_before_a_tool_call_is_reset(sample_store: InMemoryChunkStore) -> None:
    llm = ScriptedLLM(
        [tool_turn(search_call(), preamble="Let me check. "), text_turn("30 days [1].")]
    )
    events, _ = run(build(llm, service(sample_store)), "q")
    kinds = [type(e).__name__ for e in events]
    assert kinds.index("ResetEvent") > kinds.index("TokenEvent")
    assert any(isinstance(e, ResetEvent) for e in events)


def test_account_tools_are_unknown_to_anonymous_callers(sample_store: InMemoryChunkStore) -> None:
    hijacked = ToolCall("c1", "get_my_orders", {"customer_id": "someone-else"})
    llm = ScriptedLLM([tool_turn(hijacked), text_turn("Please sign in.")])
    _, result = run(build(llm, service(sample_store)), "show my orders")
    assert llm.requests[1].messages[-1].content == "Unknown tool 'get_my_orders'."
    assert [spec.name for spec in llm.requests[0].tools] == ["search_docs"]
    assert result.tools_used == ("get_my_orders",)


def test_invalid_tool_arguments_do_not_crash(sample_store: InMemoryChunkStore) -> None:
    llm = ScriptedLLM(
        [tool_turn(ToolCall("c1", "search_docs", {"query": 42})), text_turn("Sorry.")]
    )
    _, result = run(build(llm, service(sample_store)), "q")
    assert "Invalid arguments" in llm.requests[1].messages[-1].content
    assert not result.failed


def test_step_limit_returns_fallback(sample_store: InMemoryChunkStore) -> None:
    looping = [tool_turn(search_call()) for _ in range(3)]
    _, result = run(build(ScriptedLLM(looping), service(sample_store), max_steps=3), "q")
    assert result.failed and result.text == FALLBACK_TEXT


def test_llm_outage_returns_fallback_not_an_exception(sample_store: InMemoryChunkStore) -> None:
    _, result = run(build(failing_llm(), service(sample_store)), "q")
    assert result.failed and result.text == FALLBACK_TEXT


def test_tool_crash_is_contained(sample_store: InMemoryChunkStore) -> None:
    class Boom:
        def search(self, *_: object) -> object:
            raise RuntimeError("db exploded")

    llm = ScriptedLLM([tool_turn(search_call()), text_turn("I can get you a human agent.")])
    _, result = run(build(llm, Boom()), "q")
    assert "TOOL_ERROR" in llm.requests[1].messages[-1].content
    assert "db exploded" not in llm.requests[1].messages[-1].content
    assert not result.failed


def test_usage_and_trace_are_accumulated(sample_store: InMemoryChunkStore) -> None:
    llm = ScriptedLLM([tool_turn(search_call()), text_turn("30 days [1].")])
    _, result = run(build(llm, service(sample_store)), "q")
    assert result.usage.input_tokens == 20 and result.usage.output_tokens == 10
    assert [(s.kind, s.name) for s in result.trace] == [
        ("llm", "generate"),
        ("tool", "search_docs"),
        ("llm", "generate"),
    ]


def test_system_prompt_differs_by_tier() -> None:
    prompt = load_prompt("system")
    anonymous = render_system_prompt(prompt, company="Lumio Home", verified=False)
    verified = render_system_prompt(prompt, company="Lumio Home", verified=True)
    assert prompt.version == 1 and "Lumio Home" in anonymous
    assert "NOT signed in" in anonymous and "signed in. For questions" in verified


def test_citation_ledger_dedupes_and_validates() -> None:
    from uuid import uuid4

    from support_assistant.domain.documents import RetrievedChunk

    chunk = RetrievedChunk(uuid4(), uuid4(), "T", "t.md", "text")
    ledger = CitationLedger()
    assert ledger.add(chunk) == ledger.add(chunk) == 1
    assert (
        ledger.citation(1) is not None and ledger.citation(2) is None and ledger.citation(0) is None
    )


# --------------------------------------------------------------------------- offline LLM end to end
@pytest.mark.parametrize(
    ("question", "expected_source"),
    [
        ("How long do I have to return a Lumio Hub?", "returns-policy.md"),
        ("What does the blinking amber light mean?", "hub-setup-guide.pptx"),
    ],
)
def test_heuristic_llm_answers_with_a_citation(
    sample_store: InMemoryChunkStore, question: str, expected_source: str
) -> None:
    _, result = run(build(HeuristicLLM(), service(sample_store)), question)
    assert result.grounded and expected_source in {c.source_path for c in result.citations}


def test_heuristic_llm_abstains_when_nothing_is_relevant(sample_store: InMemoryChunkStore) -> None:
    _, result = run(build(HeuristicLLM(), service(sample_store)), "What is the capital of France?")
    assert result.abstained and "human agent" in result.text


def test_token_events_stream_the_answer(sample_store: InMemoryChunkStore) -> None:
    events, result = run(
        build(HeuristicLLM(), service(sample_store)), "What are your support hours?"
    )
    streamed = "".join(e.text for e in events if isinstance(e, TokenEvent))
    assert streamed.strip() == result.text.strip()
