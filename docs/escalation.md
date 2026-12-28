# Escalation

Some conversations should reach a person. This document describes when that happens, what the
person receives, and what is deliberately left out.

## Triggers

Two layers, because they fail differently.

**Deterministic policy** (`application/escalation_policy.py`). Checked on every customer message
*before* the model runs. A match produces a fixed, reviewed reply and a handoff; the model never
sees the message. These topics carry financial, legal or safety consequences, so the response must
not depend on model behaviour or on prompt injection.

| Reason | Priority | Examples |
|---|---|---|
| `security` | urgent | account hacked, unauthorised charge, fraud, compromised login |
| `legal` | high | lawyer, suing, consumer-protection reports |
| `churn_risk` | normal | closing or deleting the account, cancelling a membership, switching to a competitor |
| `large_refund` | high | a refund request at or above `LARGE_REFUND_THRESHOLD_USD` (default 200) |
| `negative_sentiment` | normal | strong abuse, shouting, repeated exclamation marks, several weaker negatives |
| `user_requested` | normal | "talk to a human", "get me a manager", agreeing to the assistant's offer of one |

When several match, the most serious wins (security, legal, churn, refund, sentiment, request).

**Outcome signals** (after the model answers). Two unanswerable questions in a row escalate as
`low_confidence`; an upstream failure escalates as `system_error`, so an outage hands the customer
to a person instead of stranding them.

**Model judgement.** The model also has an `escalate_to_human` tool for cases the rules cannot
see. It may only choose `user_requested`, `low_confidence` or `other`. It cannot raise a security
or legal handoff itself, and the tool is idempotent.

Not implemented on purpose: "escalate when authentication fails on an account question". Asking
the customer to sign in is the correct response, and routing unauthenticated people to staff would
only add noise.

Recall is favoured over precision for the policy rules. A needless handoff costs a minute of an
agent's time; a missed fraud report costs far more. The evaluation suite measures both.

## The handoff

A `handoffs` row is created once per conversation (a partial unique index enforces it, so a
double click or a retry cannot create two). It carries:

- reason, priority, intent bucket and the customer id when signed in
- a summary built deterministically from the transcript: first and latest message, what was
  tried (documentation searches, account lookups, unanswered questions) and the sources cited.
  No model writes it, so it cannot embellish
- an optional contact email. Anonymous visitors are asked for one; signed-in customers are not

Escalation is limited to three per conversation per hour.

The customer is told when to expect a reply from the configured support hours
(`SUPPORT_TIMEZONE`, `SUPPORT_OPEN_HOUR`, `SUPPORT_CLOSE_HOUR`, weekdays), including the next
opening time when the desk is closed.

## Agent desk

Staff roles (`agent`, `admin`) use `/v1/agent/*`:

- `GET /handoffs?status=` is the queue, urgent first and then oldest first
- `GET /handoffs/{id}` returns the handoff and the transcript. Reading a customer's conversation
  is audited like any other access to their data
- `POST /handoffs/{id}/claim` is atomic. A second agent receives `409`
- `POST /handoffs/{id}/resolve` needs a note and only works for the agent who claimed it
- `POST /messages/{id}/feedback` records an up or down verdict on an AI answer, one per agent and
  message. `GET /feedback/export` (admin) returns question, answer and verdict rows to review and
  promote into the evaluation datasets

Customers use `POST /v1/conversations/{id}/escalate`, `GET .../handoff` and
`POST .../handoff/contact`. Chat responses and the SSE stream include an `escalation` object or
event so the interface can show a banner and, when needed, a contact form.

## Rollout hold-back

During a staged rollout, conversations outside `ROLLOUT_PERCENT` are handed straight to a person
(`rollout_holdback`, normal priority) and, when `SHADOW_DRAFTS` is on, the assistant writes a private
draft after the customer has their reply. Drafts are stored as assistant messages flagged
`shadow`; they are excluded from the customer's history, from the model's context and from the
message cap, and appear in the agent desk marked as not sent. See [pilot.md](pilot.md).

## Known limits

- The handoffs table is the system of record. Pushing tickets to a real helpdesk is deferred with
  the real CRM; the `HandoffRepository` port is where that sink would be added.
- Nothing notifies staff yet: agents poll the queue. A webhook or email sink is future work.
- The keyword rules are English-only and were written by the same people who wrote the
  evaluation cases, so the 100 % offline scores overstate real-world accuracy. Treat them as a
  regression guard, and grow the dataset from real conversations and agent feedback.
- The contact email is stored in plain text on the handoff and is not verified.
