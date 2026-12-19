"""When must a human take over? Deterministic, auditable rules; no model in the loop.

Safety-relevant topics (security incidents, legal threats, account closure, large refunds) are
decided here rather than left to the model, so they cannot be talked around and every decision
is testable. Rules favour recall for those topics and precision for sentiment.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from support_assistant.domain.escalation import DEFAULT_PRIORITY, HandoffReason, Priority

_FLAGS = re.IGNORECASE

_SECURITY = re.compile(
    r"\b(hacked|hacker|compromised|unauthori[sz]ed|fraud\w*|stolen|identity theft|phishing|"
    r"data breach|someone (?:else )?(?:logged|got|broke) into|"
    r"(?:did not|didn'?t|never) (?:make|authori[sz]e|place) (?:this|that|these|those|any))",
    _FLAGS,
)
_LEGAL = re.compile(
    r"\b(lawyers?|attorneys?|lawsuit|sue|suing|legal action|small claims|court order|"
    r"attorney general|consumer protection|take (?:you|this) to court|solicitor)\b",
    _FLAGS,
)
_CHURN = re.compile(
    r"\b(?:close|delete|deactivate|terminate|shut down) (?:my|the) (?:account|membership)\b|"
    r"\bcancel (?:my|the) (?:account|membership)\b|"
    r"\b(?:switching|moving) to (?:a )?(?:competitor|another (?:brand|company))\b|"
    r"\bnever (?:buy|order|shop)\b.{0,20}\b(?:again|from you)\b",
    _FLAGS,
)
_REFUND = re.compile(r"\brefund(?:s|ed)?\b", _FLAGS)
_AMOUNT = re.compile(r"(?:\$|usd\s?)\s?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{2}))?", _FLAGS)
_STRONG_NEGATIVE = re.compile(
    r"\b(furious|outraged|unacceptable|ridiculous|disgusting|worst|incompetent|scam|rip.?off|"
    r"fed up|sick of|appalling|pathetic)\b",
    _FLAGS,
)
_WEAK_NEGATIVE = re.compile(
    r"\b(terrible|awful|useless|angry|hate|waste of (?:time|money)|horrible|frustrat\w+)\b", _FLAGS
)
_HUMAN_REQUEST = re.compile(
    r"\b(?:talk|speak|chat|connect|transfer|put me through|get me)\b.{0,30}"
    r"\b(?:human|person|agent|representative|someone|staff|manager|supervisor)\b|"
    r"\b(?:real|live) (?:person|human|agent)\b|"
    r"\b(?:human|live) (?:agent|support|help)\b|"
    r"\bescalate\b|\bi (?:want|need) (?:a |an )?(?:human|person|agent|manager)\b",
    _FLAGS,
)
_NOT_A_REQUEST = re.compile(r"\b(?:how|where|when|what|why) (?:do|can|could) i\b", _FLAGS)
_AFFIRMATIVE = re.compile(
    r"^\s*(?:yes|yeah|yep|yup|sure|ok(?:ay)?|please|go ahead|do it)\b[\s,.!]*"
    r"(?:please|thanks|thank you)?[\s.!]*$",
    _FLAGS,
)

HUMAN_OFFER_MARKER = "human agent"  # present in every assistant offer to escalate


@dataclass(frozen=True, slots=True)
class PolicyDecision:
    reason: HandoffReason
    priority: Priority


def _decision(reason: HandoffReason) -> PolicyDecision:
    return PolicyDecision(reason, DEFAULT_PRIORITY[reason])


def _is_shouting(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return len(letters) >= 15 and sum(c.isupper() for c in letters) / len(letters) > 0.7


def _largest_amount_cents(text: str) -> int:
    best = 0
    for match in _AMOUNT.finditer(text):
        dollars = int(match.group(1).replace(",", ""))
        best = max(best, dollars * 100 + int(match.group(2) or 0))
    return best


def check_message(
    text: str, *, offered_human: bool = False, refund_threshold_cents: int = 20_000
) -> PolicyDecision | None:
    """Triggers decided from the customer's message alone. Highest-impact reason wins."""
    if _SECURITY.search(text):
        return _decision(HandoffReason.SECURITY)
    if _LEGAL.search(text):
        return _decision(HandoffReason.LEGAL)
    if _CHURN.search(text):
        return _decision(HandoffReason.CHURN_RISK)
    if _REFUND.search(text) and _largest_amount_cents(text) >= refund_threshold_cents:
        return _decision(HandoffReason.LARGE_REFUND)
    weak = len(_WEAK_NEGATIVE.findall(text))
    if _STRONG_NEGATIVE.search(text) or weak >= 2 or _is_shouting(text) or text.count("!") >= 4:
        return _decision(HandoffReason.NEGATIVE_SENTIMENT)
    if _HUMAN_REQUEST.search(text) and not _NOT_A_REQUEST.search(text):
        return _decision(HandoffReason.USER_REQUESTED)
    if offered_human and _AFFIRMATIVE.match(text):
        return _decision(HandoffReason.USER_REQUESTED)
    return None


def check_outcome(
    *, abstained: bool, failed: bool, previous_abstained: bool
) -> PolicyDecision | None:
    """Triggers decided after the assistant has tried to answer."""
    if failed:
        return _decision(HandoffReason.SYSTEM_ERROR)
    if abstained and previous_abstained:
        return _decision(HandoffReason.LOW_CONFIDENCE)
    return None
