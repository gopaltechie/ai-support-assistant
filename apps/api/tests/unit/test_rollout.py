from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from support_assistant.adapters.memory.accounts import InMemoryConversationRepository
from support_assistant.adapters.memory.crm import InMemoryAuditLog
from support_assistant.adapters.memory.handoffs import InMemoryHandoffRepository
from support_assistant.adapters.security.ratelimit import InMemoryRateLimiter
from support_assistant.agent.chat import ChatService, ChatSettings, ConversationStarted
from support_assistant.agent.orchestrator import FinalEvent, Orchestrator
from support_assistant.agent.prompt_library import load_prompt
from support_assistant.agent.tools import ToolRegistry
from support_assistant.application.escalation import EscalationService
from support_assistant.application.handoff_desk import HandoffDesk, feedback_rows
from support_assistant.application.rollout import in_rollout
from support_assistant.domain.accounts import Principal, Role, StoredMessage
from support_assistant.domain.errors import UpstreamUnavailable
from support_assistant.domain.escalation import HandoffReason
from tests.fakes import FakeClock, ScriptedLLM, text_turn


class Rig:
    def __init__(self, llm: ScriptedLLM, **settings: object) -> None:
        self.clock = FakeClock()
        self.conversations = InMemoryConversationRepository()
        self.handoffs = InMemoryHandoffRepository()
        escalation = EscalationService(
            self.handoffs, self.conversations, InMemoryRateLimiter(self.clock), self.clock
        )
        orchestrator = Orchestrator(llm, ToolRegistry([]), load_prompt("system"))
        self.llm = llm
        self.chat = ChatService(
            self.conversations,
            orchestrator,
            escalation,
            self.clock,
            ChatSettings(**settings),  # type: ignore[arg-type]
        )
        self.desk = HandoffDesk(self.handoffs, self.conversations, InMemoryAuditLog(), self.clock)

    def say(self, conversation: UUID | None, text: str):  # type: ignore[no-untyped-def]
        events = list(self.chat.send(None, conversation, text))
        cid = next(e for e in events if isinstance(e, ConversationStarted)).conversation_id
        final = next(e for e in events if isinstance(e, FinalEvent)).result
        return cid, final


# --------------------------------------------------------------------- assignment
def test_assignment_is_stable_and_respects_the_extremes() -> None:
    ids = [uuid4() for _ in range(2000)]
    assert all(in_rollout(i, 100) for i in ids) and not any(in_rollout(i, 0) for i in ids)
    first = [in_rollout(i, 30) for i in ids]
    assert first == [in_rollout(i, 30) for i in ids]  # same id, same answer
    assert 0.25 < sum(first) / len(ids) < 0.35  # roughly the requested share


def test_raising_the_share_only_adds_conversations() -> None:
    ids = [uuid4() for _ in range(1000)]
    low = {i for i in ids if in_rollout(i, 10)}
    high = {i for i in ids if in_rollout(i, 40)}
    assert low <= high


# ------------------------------------------------------------------------ chat flow
def test_everyone_is_served_at_one_hundred_percent() -> None:
    rig = Rig(ScriptedLLM([text_turn("Returns take 30 days.")]), rollout_percent=100)
    _, result = rig.say(None, "How long do I have to return a hub?")
    assert result.text == "Returns take 30 days."
    assert rig.handoffs.list_queue(None, 10) == []


def test_held_back_conversations_go_to_a_person_and_get_a_private_draft() -> None:
    llm = ScriptedLLM([text_turn("Drafted: returns take 30 days.")])
    rig = Rig(llm, rollout_percent=0)
    cid, result = rig.say(None, "How long do I have to return a hub?")
    assert "member of our team will take it from here" in result.text
    assert "Drafted" not in result.text

    handoff = rig.handoffs.get_active_for_conversation(cid)
    assert handoff is not None and handoff.reason is HandoffReason.ROLLOUT_HOLDBACK

    # The draft exists for staff, but the customer's view of the conversation never includes it.
    visible = rig.chat.history(None, cid)
    assert [m.role for m in visible] == ["user", "assistant"]
    assert all("Drafted" not in m.content for m in visible)
    assert rig.conversations.count(cid) == 2
    everything = rig.conversations.recent(cid, 10, include_shadow=True)
    drafts = [m for m in everything if m.is_shadow]
    assert [d.content for d in drafts] == ["Drafted: returns take 30 days."]

    detail = rig.desk.detail(Principal(uuid4(), "a", "A", Role.AGENT), handoff.id)
    assert [m.is_shadow for m in detail.transcript] == [False, False, True]


def test_the_draft_does_not_see_our_own_hand_off_notice() -> None:
    llm = ScriptedLLM([text_turn("first draft"), text_turn("second draft")])
    rig = Rig(llm, rollout_percent=0)
    cid, _ = rig.say(None, "Where can I find the manual?")
    rig.say(cid, "And the warranty?")
    second_request = llm.requests[1]
    assert [m.role for m in second_request.messages] == ["user", "user"]
    assert not any("take it from here" in m.content for m in second_request.messages)


def test_drafts_can_be_switched_off() -> None:
    llm = ScriptedLLM([])  # any model call would raise
    rig = Rig(llm, rollout_percent=0, shadow_drafts=False)
    cid, result = rig.say(None, "How long is the warranty?")
    assert "take it from here" in result.text and llm.requests == []
    assert rig.conversations.recent(cid, 10, include_shadow=True)[-1].is_shadow is False


def test_a_failing_draft_never_affects_the_customer() -> None:
    rig = Rig(ScriptedLLM([UpstreamUnavailable("down")]), rollout_percent=0)
    cid, result = rig.say(None, "How long is the warranty?")
    assert "take it from here" in result.text and not result.failed
    assert all(not m.is_shadow for m in rig.conversations.recent(cid, 10, include_shadow=True))


def test_high_stakes_policy_still_decides_the_reason_when_held_back() -> None:
    rig = Rig(ScriptedLLM([]), rollout_percent=0, shadow_drafts=False)
    cid, _ = rig.say(None, "Someone hacked my account")
    handoff = rig.handoffs.get_active_for_conversation(cid)
    assert handoff is not None and handoff.reason is HandoffReason.SECURITY


def test_the_conversation_length_cap_ignores_drafts() -> None:
    rig = Rig(
        ScriptedLLM([text_turn("d1"), text_turn("d2")]),
        rollout_percent=0,
        max_messages_per_conversation=4,
    )
    cid, _ = rig.say(None, "one")
    rig.say(cid, "two")  # 4 visible messages, plus 2 drafts that do not count
    assert rig.conversations.count(cid) == 4


# ------------------------------------------------------------------ review material
def test_review_sample_excludes_drafts_and_old_answers() -> None:
    repo = InMemoryConversationRepository()
    now = datetime(2026, 1, 10, tzinfo=UTC)
    conversation = repo.create(None, now)

    def add(role: str, text: str, when: datetime, **meta: object) -> StoredMessage:
        message = StoredMessage(uuid4(), conversation.id, role, text, when, (), dict(meta))
        repo.append(message)
        return message

    add("user", "q", now)
    kept = add("assistant", "live answer", now)
    add("assistant", "draft", now, shadow=True)
    add("assistant", "old answer", now - timedelta(days=30))
    sample = repo.sample_answers(now - timedelta(days=7), 10)
    assert [m.id for m in sample] == [kept.id]


def test_feedback_rows_label_drafts() -> None:
    clock = FakeClock()
    conversations, handoffs = InMemoryConversationRepository(), InMemoryHandoffRepository()
    conversation = conversations.create(None, clock.now())
    conversations.append(StoredMessage(uuid4(), conversation.id, "user", "Question?", clock.now()))
    draft = StoredMessage(
        uuid4(), conversation.id, "assistant", "Draft.", clock.now(), (), {"shadow": True}
    )
    conversations.append(draft)
    desk = HandoffDesk(handoffs, conversations, InMemoryAuditLog(), clock)
    desk.rate_answer(Principal(uuid4(), "a", "A", Role.AGENT), draft.id, "down", "wrong")
    rows = feedback_rows(handoffs, conversations, 10)
    assert rows == [
        {
            "question": "Question?",
            "answer": "Draft.",
            "kind": "draft",
            "rating": "down",
            "note": "wrong",
        }
    ]


@pytest.mark.parametrize("percent", [-1, 101])
def test_settings_reject_an_out_of_range_share(percent: int) -> None:
    from support_assistant.config import Settings

    with pytest.raises(ValueError, match="rollout_percent"):
        Settings(_env_file=None, rollout_percent=percent)  # type: ignore[call-arg]
