from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from support_assistant.adapters.memory.accounts import InMemoryConversationRepository
from support_assistant.adapters.memory.crm import InMemoryAuditLog
from support_assistant.adapters.memory.handoffs import InMemoryHandoffRepository
from support_assistant.adapters.security.ratelimit import InMemoryRateLimiter
from support_assistant.agent.chat import ChatService, ConversationStarted, EscalationEvent
from support_assistant.agent.escalation_tool import EscalateToHumanTool
from support_assistant.agent.orchestrator import FinalEvent, Orchestrator, TokenEvent
from support_assistant.agent.prompt_library import load_prompt
from support_assistant.agent.tools import SearchDocsTool, ToolRegistry
from support_assistant.application.escalation import (
    EscalationService,
    SupportSchedule,
    build_handoff_summary,
    classify_intent,
)
from support_assistant.application.handoff_desk import HandoffDesk
from support_assistant.application.ports.llm import ToolCall
from support_assistant.domain.accounts import Principal, Role, StoredMessage
from support_assistant.domain.errors import (
    Conflict,
    NotFound,
    PermissionDenied,
    RateLimited,
    ValidationFailed,
)
from support_assistant.domain.escalation import HandoffReason, HandoffStatus, Priority
from support_assistant.domain.identity import mint_verified_customer
from tests.fakes import FakeClock, ScriptedLLM, failing_llm, service, text_turn, tool_turn

NOW = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)  # Monday 04:00 in New York: the desk is closed


class Rig:
    def __init__(self, sample_store, llm: ScriptedLLM, clock: FakeClock | None = None) -> None:  # type: ignore[no-untyped-def]
        self.clock = clock or FakeClock()
        self.conversations = InMemoryConversationRepository()
        self.handoffs = InMemoryHandoffRepository()
        self.audit = InMemoryAuditLog()
        self.limiter = InMemoryRateLimiter(self.clock)
        self.escalation = EscalationService(
            self.handoffs, self.conversations, self.limiter, self.clock
        )
        tools = ToolRegistry(
            [SearchDocsTool(service(sample_store)), EscalateToHumanTool(self.escalation)]
        )
        self.llm = llm
        self.chat = ChatService(
            self.conversations,
            Orchestrator(llm, tools, load_prompt("system")),
            self.escalation,
            self.clock,
        )
        self.desk = HandoffDesk(self.handoffs, self.conversations, self.audit, self.clock)

    def say(self, who: Principal | None, cid, text: str):  # type: ignore[no-untyped-def]
        events = list(self.chat.send(who, cid, text))
        started = next(e for e in events if isinstance(e, ConversationStarted))
        final = next(e for e in events if isinstance(e, FinalEvent))
        escalation = next((e for e in events if isinstance(e, EscalationEvent)), None)
        return started.conversation_id, final.result, escalation, events


def customer(name: str = "alice") -> Principal:
    user_id = uuid4()
    return Principal(
        user_id, name, name.title(), Role.CUSTOMER, mint_verified_customer(user_id, "C-1001")
    )


def staff(role: Role = Role.AGENT) -> Principal:
    return Principal(uuid4(), "agent", "Agent", role)


# ----------------------------------------------------------------------- schedule
@pytest.mark.parametrize(
    ("when", "open_", "fragment"),
    [
        (datetime(2026, 1, 5, 15, 0, tzinfo=UTC), True, "within one business hour"),  # Mon 10:00 ET
        (datetime(2026, 1, 5, 9, 0, tzinfo=UTC), False, "today from 8 am"),  # Mon 04:00 ET
        (datetime(2026, 1, 6, 2, 0, tzinfo=UTC), False, "tomorrow from 8 am"),  # Mon 21:00 ET
        (datetime(2026, 1, 10, 17, 0, tzinfo=UTC), False, "Monday from 8 am"),  # Sat 12:00 ET
    ],
)
def test_expected_response_follows_the_staffed_hours(
    when: datetime, open_: bool, fragment: str
) -> None:
    schedule = SupportSchedule()
    assert schedule.is_open(when) is open_
    assert fragment in schedule.expected_response(when)


# ------------------------------------------------------------------------- summary
def test_intent_classification() -> None:
    assert classify_intent(["My hub is offline and the light is red"]) == "technical_support"
    assert classify_intent(["I want a refund for my return"]) == "returns_refunds"
    assert classify_intent(["hello"]) == "general"


def test_summary_is_deterministic_and_complete() -> None:
    cid = uuid4()
    messages = [
        StoredMessage(uuid4(), cid, "user", "Where is my package?", NOW),
        StoredMessage(
            uuid4(),
            cid,
            "assistant",
            "It ships soon.",
            NOW,
            ({"source_path": "shipping-faq.html"},),
            {"tools": ["search_docs", "get_my_orders"]},
        ),
        StoredMessage(uuid4(), cid, "user", "That is not helpful", NOW),
        StoredMessage(uuid4(), cid, "assistant", "Sorry.", NOW, (), {"abstained": True}),
    ]
    intent, summary, tried, sources = build_handoff_summary(
        messages, HandoffReason.NEGATIVE_SENTIMENT, verified=True, note="customer upset"
    )
    assert intent == "shipping_delivery" and sources == ("shipping-faq.html",)
    assert "Searched the documentation" in tried and "Looked up the customer's orders" in tried
    assert "Could not find an answer 1 time(s)" in tried
    assert "Signed-in customer" in summary and "Where is my package?" in summary
    assert "That is not helpful" in summary and "customer upset" in summary
    assert "negative sentiment" in summary


# ---------------------------------------------------------------------- chat policy
def test_explicit_requests_skip_the_model_and_create_a_handoff(sample_store) -> None:  # type: ignore[no-untyped-def]
    rig = Rig(sample_store, ScriptedLLM([]))  # any model call would raise IndexError
    cid, result, escalation, events = rig.say(None, None, "I want to talk to a human")
    assert escalation is not None and escalation.reason == "user_requested"
    assert escalation.needs_contact is True  # anonymous visitors must leave a way to reach them
    assert "email" in result.text and "human agent" in result.text
    assert rig.llm.requests == []
    assert any(isinstance(e, TokenEvent) for e in events)
    handoff = rig.handoffs.get_active_for_conversation(cid)
    assert handoff is not None and handoff.status is HandoffStatus.OPEN


def test_security_reports_are_urgent_and_never_reach_the_model(sample_store) -> None:  # type: ignore[no-untyped-def]
    rig = Rig(sample_store, ScriptedLLM([]))
    who = customer()
    cid, result, escalation, _ = rig.say(who, None, "Someone hacked my account!")
    handoff = rig.handoffs.get_active_for_conversation(cid)
    assert handoff is not None and handoff.priority is Priority.URGENT
    assert (
        handoff.customer_id == "C-1001" and escalation is not None and not escalation.needs_contact
    )
    assert "can't change anything on your account" in result.text


def test_a_second_trigger_reuses_the_open_handoff(sample_store) -> None:  # type: ignore[no-untyped-def]
    rig = Rig(sample_store, ScriptedLLM([]))
    who = customer()
    cid, *_ = rig.say(who, None, "I want to talk to a human")
    _, result, _, _ = rig.say(who, cid, "I said I want a human agent!")
    assert "already has this conversation" in result.text
    assert len(rig.handoffs.list_queue(None, 10)) == 1


def test_agreeing_to_the_assistants_offer_hands_over(sample_store) -> None:  # type: ignore[no-untyped-def]
    rig = Rig(
        sample_store,
        ScriptedLLM([text_turn("I can connect you with a human agent if you'd like.")]),
    )
    who = customer()
    cid, *_ = rig.say(who, None, "tell me something obscure")
    _, _, escalation, _ = rig.say(who, cid, "yes please")
    assert escalation is not None and escalation.reason == "user_requested"


def test_two_unanswerable_questions_in_a_row_escalate(sample_store) -> None:  # type: ignore[no-untyped-def]
    rig = Rig(sample_store, ScriptedLLM([]))
    from support_assistant.adapters.llm.heuristic import HeuristicLLM

    rig = Rig(sample_store, HeuristicLLM())  # type: ignore[arg-type]
    who = customer()
    cid, first, escalation, _ = rig.say(who, None, "What is the capital of France?")
    assert first.abstained and escalation is None
    _, second, escalation, _ = rig.say(who, cid, "And what about the capital of Spain?")
    assert escalation is not None and escalation.reason == "low_confidence"
    assert "passed this to a human agent" in second.text


def test_one_abstention_then_an_answer_does_not_escalate(sample_store) -> None:  # type: ignore[no-untyped-def]
    from support_assistant.adapters.llm.heuristic import HeuristicLLM

    rig = Rig(sample_store, HeuristicLLM())  # type: ignore[arg-type]
    cid, *_ = rig.say(None, None, "What is the capital of France?")
    _, answer, escalation, _ = rig.say(None, cid, "How long do I have to return a Lumio Hub?")
    assert answer.grounded and escalation is None


def test_an_outage_hands_over_instead_of_stranding_the_customer(sample_store) -> None:  # type: ignore[no-untyped-def]
    rig = Rig(sample_store, failing_llm())
    _, result, escalation, _ = rig.say(customer(), None, "How long is the warranty?")
    assert result.failed and escalation is not None and escalation.reason == "system_error"
    assert "having trouble right now" in result.text


def test_the_model_can_escalate_through_its_tool(sample_store) -> None:  # type: ignore[no-untyped-def]
    llm = ScriptedLLM(
        [
            tool_turn(
                ToolCall(
                    "1",
                    "escalate_to_human",
                    {"reason": "other", "note": "needs a refund exception"},
                )
            ),
            text_turn("I've asked a person to help."),
        ]
    )
    rig = Rig(sample_store, llm)
    cid, result, escalation, _ = rig.say(customer(), None, "my situation is complicated")
    assert escalation is not None and escalation.reason == "model_requested"
    tool_message = next(m for m in llm.requests[1].messages if m.role == "tool")
    assert tool_message.content.startswith("HANDOFF_CREATED")
    handoff = rig.handoffs.get_active_for_conversation(cid)
    assert handoff is not None and "needs a refund exception" in handoff.summary
    assert result.text == "I've asked a person to help."


def test_the_tool_is_idempotent_and_rejects_invented_reasons(sample_store) -> None:  # type: ignore[no-untyped-def]
    llm = ScriptedLLM(
        [
            tool_turn(ToolCall("1", "escalate_to_human", {"reason": "security"})),  # not allowed
            text_turn("ok"),
            tool_turn(ToolCall("2", "escalate_to_human", {"reason": "other"})),
            text_turn("ok"),
        ]
    )
    rig = Rig(sample_store, llm)
    who = customer()
    cid, *_ = rig.say(who, None, "help me")
    handoff = rig.handoffs.get_active_for_conversation(cid)
    assert handoff is not None and handoff.reason is HandoffReason.MODEL_REQUESTED  # not SECURITY
    rig.say(who, cid, "still stuck")
    assert len(rig.handoffs.list_queue(None, 10)) == 1
    again = next(m for m in llm.requests[3].messages if m.role == "tool")
    assert again.content.startswith("HANDOFF_ALREADY_OPEN")


def test_escalating_is_rate_limited_per_conversation(sample_store) -> None:  # type: ignore[no-untyped-def]
    rig = Rig(sample_store, ScriptedLLM([]))
    who, agent = customer(), staff()
    cid, *_ = rig.say(who, None, "talk to a human")
    for _ in range(2):  # three escalations are allowed per conversation per hour
        handoff = rig.handoffs.get_active_for_conversation(cid)
        assert handoff is not None
        rig.desk.claim(agent, handoff.id)
        rig.desk.resolve(agent, handoff.id, "sorted")
        rig.say(who, cid, "talk to a human again")
    handoff = rig.handoffs.get_active_for_conversation(cid)
    assert handoff is not None
    rig.desk.claim(agent, handoff.id)
    rig.desk.resolve(agent, handoff.id, "sorted")
    with pytest.raises(RateLimited):
        list(rig.chat.send(who, cid, "talk to a human one more time"))


# ----------------------------------------------------------------- button + contact
def test_the_button_creates_a_handoff_without_the_model(sample_store) -> None:  # type: ignore[no-untyped-def]
    rig = Rig(sample_store, ScriptedLLM([text_turn("hi")]))
    cid, *_ = rig.say(None, None, "hello")
    handoff, created = rig.chat.request_human(
        None, cid, note="prefers email", contact_email="Pat@Example.com"
    )
    assert created and handoff.contact_email == "pat@example.com" and not handoff.needs_contact
    again, created = rig.chat.request_human(None, cid)
    assert not created and again.id == handoff.id


def test_contact_can_be_left_afterwards_and_is_validated(sample_store) -> None:  # type: ignore[no-untyped-def]
    rig = Rig(sample_store, ScriptedLLM([]))
    cid, *_ = rig.say(None, None, "talk to a human")
    with pytest.raises(ValidationFailed):
        rig.chat.leave_contact(None, cid, "not-an-email")
    updated = rig.chat.leave_contact(None, cid, "pat@example.com")
    assert updated.contact_email == "pat@example.com" and not updated.needs_contact


def test_other_users_cannot_escalate_or_read_someone_elses_conversation(sample_store) -> None:  # type: ignore[no-untyped-def]
    rig = Rig(sample_store, ScriptedLLM([text_turn("hi")]))
    cid, *_ = rig.say(customer("alice"), None, "hello")
    mallory = customer("mallory")
    with pytest.raises(NotFound):
        rig.chat.request_human(mallory, cid)
    with pytest.raises(NotFound):
        rig.chat.handoff_for(mallory, cid)
    with pytest.raises(NotFound):
        rig.chat.leave_contact(None, cid, "x@example.com")


# ------------------------------------------------------------------------ agent desk
def seeded_queue(rig: Rig):  # type: ignore[no-untyped-def]
    ids = {}
    for label, text in (
        ("normal", "talk to a human"),
        ("urgent", "I was hacked"),
        ("high", "I'll sue"),
    ):
        cid, *_ = rig.say(customer(label), None, text)
        ids[label] = rig.handoffs.get_active_for_conversation(cid).id  # type: ignore[union-attr]
        rig.clock.advance(minutes=1)
    return ids


def test_queue_is_ordered_by_urgency_then_age(sample_store) -> None:  # type: ignore[no-untyped-def]
    rig = Rig(sample_store, ScriptedLLM([]))
    ids = seeded_queue(rig)
    ordered = [h.id for h in rig.desk.queue(staff(), HandoffStatus.OPEN)]
    assert ordered == [ids["urgent"], ids["high"], ids["normal"]]


def test_only_staff_can_use_the_desk(sample_store) -> None:  # type: ignore[no-untyped-def]
    rig = Rig(sample_store, ScriptedLLM([]))
    with pytest.raises(PermissionDenied):
        rig.desk.queue(customer(), None)
    with pytest.raises(PermissionDenied):
        rig.desk.export_feedback(staff(Role.AGENT))


def test_claim_is_exclusive_and_only_the_holder_resolves(sample_store) -> None:  # type: ignore[no-untyped-def]
    rig = Rig(sample_store, ScriptedLLM([]))
    ids = seeded_queue(rig)
    first, second = staff(), staff()
    rig.desk.claim(first, ids["urgent"])
    with pytest.raises(Conflict):
        rig.desk.claim(second, ids["urgent"])
    with pytest.raises(Conflict):
        rig.desk.resolve(second, ids["urgent"], "done")
    with pytest.raises(ValidationFailed):
        rig.desk.resolve(first, ids["urgent"], "   ")
    resolved = rig.desk.resolve(first, ids["urgent"], "Reset credentials and secured the account.")
    assert resolved.status is HandoffStatus.RESOLVED and resolved.resolution_note
    with pytest.raises(Conflict):
        rig.desk.resolve(first, ids["urgent"], "again")
    with pytest.raises(NotFound):
        rig.desk.claim(first, uuid4())


def test_reading_a_transcript_is_audited_and_includes_the_conversation(sample_store) -> None:  # type: ignore[no-untyped-def]
    rig = Rig(sample_store, ScriptedLLM([]))
    ids = seeded_queue(rig)
    agent = staff()
    detail = rig.desk.detail(agent, ids["urgent"])
    assert [m.role for m in detail.transcript] == ["user", "assistant"]
    events = rig.audit.for_customer("C-1001", 5)
    assert [e.action for e in events] == ["handoff.read"] and events[0].actor_user_id == str(
        agent.user_id
    )


def test_feedback_is_stored_per_agent_and_exported_for_admins(sample_store) -> None:  # type: ignore[no-untyped-def]
    llm = ScriptedLLM([text_turn("Returns take 30 days.")])
    rig = Rig(sample_store, llm)
    cid, *_ = rig.say(None, None, "How long do I have to return a Lumio Hub?")
    answer = next(m for m in rig.conversations.recent(cid, 10) if m.role == "assistant")
    agent, admin = staff(), staff(Role.ADMIN)
    rig.desk.rate_answer(agent, answer.id, "up", "")
    rig.desk.rate_answer(agent, answer.id, "down", "missed the restocking fee")  # replaces
    rows = rig.desk.export_feedback(admin)
    assert rows == [
        {
            "question": "How long do I have to return a Lumio Hub?",
            "answer": "Returns take 30 days.",
            "kind": "answer",
            "rating": "down",
            "note": "missed the restocking fee",
        }
    ]
    with pytest.raises(ValidationFailed):
        rig.desk.rate_answer(agent, answer.id, "meh", "")
    user_message = next(m for m in rig.conversations.recent(cid, 10) if m.role == "user")
    with pytest.raises(NotFound):
        rig.desk.rate_answer(agent, user_message.id, "up", "")
