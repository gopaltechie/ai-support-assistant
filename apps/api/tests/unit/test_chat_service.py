from __future__ import annotations

import pytest

from support_assistant.adapters.memory.accounts import InMemoryConversationRepository
from support_assistant.adapters.memory.handoffs import InMemoryHandoffRepository
from support_assistant.adapters.security.ratelimit import InMemoryRateLimiter
from support_assistant.agent.chat import ChatService, ChatSettings, ConversationStarted
from support_assistant.agent.orchestrator import FinalEvent, Orchestrator
from support_assistant.agent.prompt_library import load_prompt
from support_assistant.agent.tools import SearchDocsTool, ToolRegistry
from support_assistant.application.escalation import EscalationService
from support_assistant.domain.accounts import Principal, Role
from support_assistant.domain.errors import NotFound, ValidationFailed
from support_assistant.domain.identity import mint_verified_customer
from tests.fakes import FakeClock, ScriptedLLM, service, text_turn


def principal(name: str) -> Principal:
    from uuid import uuid4

    user_id = uuid4()
    return Principal(
        user_id, name, name.title(), Role.CUSTOMER, mint_verified_customer(user_id, "C-1")
    )


def build(sample_store, llm: ScriptedLLM, settings: ChatSettings | None = None) -> ChatService:
    tools = ToolRegistry([SearchDocsTool(service(sample_store))])
    orchestrator = Orchestrator(llm, tools, load_prompt("system"))
    clock, conversations = FakeClock(), InMemoryConversationRepository()
    escalation = EscalationService(
        InMemoryHandoffRepository(), conversations, InMemoryRateLimiter(clock), clock
    )
    return ChatService(conversations, orchestrator, escalation, clock, settings)


def run(chat: ChatService, who: Principal | None, cid, text: str) -> tuple[object, str]:
    events = list(chat.send(who, cid, text))
    started = next(e for e in events if isinstance(e, ConversationStarted))
    final = next(e for e in events if isinstance(e, FinalEvent))
    return started.conversation_id, final.result.text


def test_new_conversation_persists_both_sides_with_citations(sample_store) -> None:
    chat = build(sample_store, ScriptedLLM([text_turn("Hello!")]))
    cid, answer = run(chat, None, None, "hi there")
    saved = chat.history(None, cid)
    assert [(m.role, m.content) for m in saved] == [("user", "hi there"), ("assistant", answer)]


def test_prior_turns_are_sent_to_the_model_as_history(sample_store) -> None:
    llm = ScriptedLLM([text_turn("first answer"), text_turn("second answer")])
    chat = build(sample_store, llm)
    cid, _ = run(chat, None, None, "first question")
    run(chat, None, cid, "second question")
    sent = [(m.role, m.content) for m in llm.requests[1].messages]
    assert sent == [
        ("user", "first question"),
        ("assistant", "first answer"),
        ("user", "second question"),
    ]


def test_history_window_is_bounded(sample_store) -> None:
    llm = ScriptedLLM([text_turn(f"a{i}") for i in range(6)])
    chat = build(sample_store, llm, ChatSettings(history_messages=4))
    cid = None
    for i in range(6):
        cid, _ = run(chat, None, cid, f"q{i}")
    assert len(llm.requests[-1].messages) == 5  # 4 remembered + the new question


def test_users_cannot_read_or_continue_each_others_conversations(sample_store) -> None:
    chat = build(sample_store, ScriptedLLM([text_turn("hi")] * 4))
    alice, bob = principal("alice"), principal("bob")
    cid, _ = run(chat, alice, None, "my private question")
    with pytest.raises(NotFound):
        chat.history(bob, cid)
    with pytest.raises(NotFound):
        chat.send(bob, cid, "hello")
    with pytest.raises(NotFound):
        chat.history(None, cid)


def test_anonymous_conversations_are_not_adoptable_by_a_signed_in_user(sample_store) -> None:
    chat = build(sample_store, ScriptedLLM([text_turn("hi")] * 2))
    cid, _ = run(chat, None, None, "hello")
    with pytest.raises(NotFound):
        chat.send(principal("alice"), cid, "continue")


def test_unknown_conversation_ids_look_the_same_as_foreign_ones(sample_store) -> None:
    from uuid import uuid4

    chat = build(sample_store, ScriptedLLM([]))
    with pytest.raises(NotFound, match="Conversation not found"):
        chat.send(None, uuid4(), "hello")


@pytest.mark.parametrize("text", ["", "   \n\t "])
def test_blank_messages_are_rejected_before_anything_is_stored(sample_store, text: str) -> None:
    chat = build(sample_store, ScriptedLLM([]))
    with pytest.raises(ValidationFailed):
        chat.send(None, None, text)


def test_overlong_messages_are_rejected(sample_store) -> None:
    chat = build(sample_store, ScriptedLLM([]), ChatSettings(max_message_chars=50))
    with pytest.raises(ValidationFailed, match="too long"):
        chat.send(None, None, "x" * 51)


def test_conversation_length_is_capped(sample_store) -> None:
    chat = build(
        sample_store,
        ScriptedLLM([text_turn("ok")] * 3),
        ChatSettings(max_messages_per_conversation=4),
    )
    cid = None
    for _ in range(2):
        cid, _ = run(chat, None, cid, "hello")
    with pytest.raises(ValidationFailed, match="start a new one"):
        chat.send(None, cid, "again")


def test_errors_surface_before_streaming_starts(sample_store) -> None:
    chat = build(sample_store, ScriptedLLM([]))
    with pytest.raises(ValidationFailed):
        chat.send(None, None, "")  # raised by send() itself, not lazily during iteration
