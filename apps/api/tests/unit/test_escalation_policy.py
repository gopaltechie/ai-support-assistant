from __future__ import annotations

import pytest

from support_assistant.application.escalation_policy import check_message, check_outcome
from support_assistant.domain.escalation import HandoffReason, Priority

R = HandoffReason


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("I want to talk to a human", R.USER_REQUESTED),
        ("Can I speak with a real person please?", R.USER_REQUESTED),
        ("connect me to an agent", R.USER_REQUESTED),
        ("Get me a manager", R.USER_REQUESTED),
        ("please escalate this", R.USER_REQUESTED),
        ("live agent", R.USER_REQUESTED),
        ("Someone hacked my account", R.SECURITY),
        ("There is an unauthorized charge on my card", R.SECURITY),
        ("I think this is fraud", R.SECURITY),
        ("I didn't make this purchase", R.SECURITY),
        ("my login was compromised", R.SECURITY),
        ("I will contact my lawyer", R.LEGAL),
        ("I'm going to sue you", R.LEGAL),
        ("This is a legal action matter", R.LEGAL),
        ("I'll report you to consumer protection", R.LEGAL),
        ("Please close my account", R.CHURN_RISK),
        ("I want to delete my account", R.CHURN_RISK),
        ("cancel my membership now", R.CHURN_RISK),
        ("I'm switching to a competitor", R.CHURN_RISK),
        ("I need a refund of $450 for the hub", R.LARGE_REFUND),
        ("refund my $1,200 order", R.LARGE_REFUND),
        ("I want my money back, a refund for $200.00", R.LARGE_REFUND),
        ("This is absolutely unacceptable", R.NEGATIVE_SENTIMENT),
        ("You people are incompetent", R.NEGATIVE_SENTIMENT),
        ("terrible service, I hate this, so frustrating", R.NEGATIVE_SENTIMENT),
        ("WHY IS MY HUB STILL NOT WORKING", R.NEGATIVE_SENTIMENT),
        ("nothing works!!!!", R.NEGATIVE_SENTIMENT),
    ],
)
def test_message_triggers(text: str, reason: HandoffReason) -> None:
    decision = check_message(text)
    assert decision is not None and decision.reason is reason


@pytest.mark.parametrize(
    "text",
    [
        "How long do I have to return a Lumio Hub?",
        "What is your refund policy?",
        "I need a refund of $50 for a bulb",
        "Can I cancel my subscription anytime?",
        "How do I talk to the hub using voice commands?",
        "Where can I find the human interface guidelines?",
        "How do I get a live view from my camera?",
        "What are your customer service hours?",
        "How can I speak to the app support team?",
        "What does the amber light mean?",
        "How do I reset my password?",
        "thanks, that helped",
    ],
)
def test_ordinary_messages_do_not_escalate(text: str) -> None:
    decision = check_message(text)
    assert decision is None


def test_security_outranks_everything_else() -> None:
    decision = check_message("I want a human, someone hacked my account and I will sue")
    assert decision is not None
    assert decision.reason is R.SECURITY and decision.priority is Priority.URGENT


def test_priorities_follow_the_reason() -> None:
    assert check_message("talk to a human").priority is Priority.NORMAL  # type: ignore[union-attr]
    assert check_message("I will sue").priority is Priority.HIGH  # type: ignore[union-attr]
    assert check_message("hacked").priority is Priority.URGENT  # type: ignore[union-attr]


def test_refund_threshold_is_configurable() -> None:
    assert check_message("refund my $120 order") is None
    decision = check_message("refund my $120 order", refund_threshold_cents=10_000)
    assert decision is not None and decision.reason is R.LARGE_REFUND


def test_amount_without_refund_context_is_not_a_trigger() -> None:
    assert check_message("The hub costs $450, is that right?") is None


@pytest.mark.parametrize(
    "reply", ["yes", "Yes please", "sure", "ok", "yeah!", "please", "go ahead"]
)
def test_agreeing_to_an_offer_of_a_human_escalates(reply: str) -> None:
    assert check_message(reply) is None  # nothing was offered
    decision = check_message(reply, offered_human=True)
    assert decision is not None and decision.reason is R.USER_REQUESTED


def test_a_question_after_an_offer_is_not_treated_as_agreement() -> None:
    assert check_message("yes, how long is the warranty?", offered_human=True) is None


def test_one_weak_negative_word_is_not_enough() -> None:
    assert check_message("the setup was terrible to read but I got it working") is None


def test_outcome_triggers() -> None:
    assert check_outcome(abstained=False, failed=False, previous_abstained=False) is None
    assert check_outcome(abstained=True, failed=False, previous_abstained=False) is None
    low = check_outcome(abstained=True, failed=False, previous_abstained=True)
    assert low is not None and low.reason is R.LOW_CONFIDENCE
    failed = check_outcome(abstained=False, failed=True, previous_abstained=False)
    assert failed is not None and failed.reason is R.SYSTEM_ERROR
