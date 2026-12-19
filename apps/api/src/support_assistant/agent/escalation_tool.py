"""`escalate_to_human`: lets the model hand over when it judges a person is needed.

The deterministic policy (application/escalation_policy.py) handles the high-stakes topics
itself; this tool covers everything else the model notices (a confused customer, a request it
cannot fulfil). It is idempotent per conversation and rate limited by the service.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from support_assistant.agent.tools import CitationLedger, ToolOutcome
from support_assistant.application.context import RequestContext
from support_assistant.application.escalation import EscalationService
from support_assistant.application.ports.llm import ToolSpec
from support_assistant.domain.escalation import HandoffReason

_ALLOWED = {
    "user_requested": HandoffReason.USER_REQUESTED,
    "other": HandoffReason.MODEL_REQUESTED,
    "low_confidence": HandoffReason.LOW_CONFIDENCE,
}


class EscalateToHumanTool:
    requires_verified = False
    status_text = "Contacting a human agent…"
    spec = ToolSpec(
        "escalate_to_human",
        "Hand the conversation to a human support agent. Use when the customer asks for a person, "
        "or when you cannot resolve their problem with the documentation and account tools.",
        {
            "type": "object",
            "properties": {
                "reason": {
                    "type": "string",
                    "enum": sorted(_ALLOWED),
                    "description": "Why a human is needed.",
                },
                "note": {"type": "string", "description": "One sentence of context for the agent."},
            },
            "required": ["reason"],
        },
    )

    def __init__(self, escalation: EscalationService) -> None:
        self._escalation = escalation

    def run(
        self, ctx: RequestContext, arguments: dict[str, Any], ledger: CitationLedger
    ) -> ToolOutcome:
        if ctx.conversation_id is None:
            return ToolOutcome("TOOL_ERROR: there is no conversation to hand over.", ok=False)
        reason = _ALLOWED.get(str(arguments.get("reason")), HandoffReason.MODEL_REQUESTED)
        note = arguments.get("note")
        handoff, created = self._escalation.escalate(
            UUID(ctx.conversation_id),
            reason,
            requester_user_id=ctx.customer.user_id if ctx.customer else None,
            customer_id=ctx.customer.customer_id if ctx.customer else None,
            note=note if isinstance(note, str) else None,
        )
        state = "created" if created else "already open"
        expected = self._escalation.expected_response()
        contact = (
            " The customer is not signed in: ask them to leave an email address."
            if handoff.needs_contact
            else ""
        )
        return ToolOutcome(
            f"HANDOFF_{state.upper().replace(' ', '_')}: a human agent has been notified. "
            f"Tell the customer: {expected}{contact} They will not need to repeat themselves.",
            detail={"handoff_id": str(handoff.id), "reason": reason.value},
        )
