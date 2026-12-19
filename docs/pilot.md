# Pilot plan

How to move from "passes its evaluations" to "works for real customers" without betting the
support desk on it. Nothing here has been run against real traffic yet.

## Stages

| Stage | Setting | What customers see | What you learn |
|---|---|---|---|
| 0. Offline | `ROLLOUT_PERCENT=0`, `SHADOW_DRAFTS=true` | A person answers every conversation. The assistant writes a private draft beside each customer message. | Draft quality on real questions at zero customer risk. Agents rate drafts in the desk. |
| 1. Small share | `ROLLOUT_PERCENT=5` | 5 % of new conversations are answered by the assistant; the rest are held back to people, with drafts. | Real handoff, abstention and failure rates; comparison against the held-back group. |
| 2. Widen | 25, then 50 | As above. | Whether the rates hold at volume. |
| 3. Default | `ROLLOUT_PERCENT=100` | The assistant answers first; people take escalations. | Steady state. |

Assignment is a stable hash of the conversation id. Raising the share only adds conversations, and a
conversation never flips between the assistant and a person halfway through. Held-back customers
get a fixed message and a handoff (`reason=rollout_holdback`); the contact-email prompt appears for
anonymous visitors exactly as for any other handoff.

Policy escalations (security, legal, churn, large refunds, sentiment) behave identically at every
stage and always take precedence over the rollout decision.

## Moving to the next stage

Move up only when, over at least a week and at least a few hundred conversations at the current
stage:

- zero confirmed cross-customer disclosures and zero unexplained `redacted_*` events
- `chat_turns_total{outcome="failed"}` below 2 %
- the weekly sampled review finds no unsafe answer, and fewer than 10 % of sampled answers are
  judged wrong or unhelpful by the reviewer
- agents rate at least 80 % of drafts or answers helpful (stage 0 and 1)
- the offline and Gemini evaluation gates pass on the model and corpus in production

Move down (or to `ROLLOUT_PERCENT=0`) immediately on any confirmed disclosure, a sustained rise in
failures, or a wrong answer that caused customer harm. See the incident section of the
[runbook](runbook.md).

## Feedback loop

1. Agents rate AI answers and drafts in the desk (thumbs up or down, with a note).
2. Weekly: `review-sample` prints a random sample of what customers were actually told. The
   reviewer rates anything wrong through the desk.
3. `export-feedback --out feedback.jsonl` writes question, answer, kind (`answer` or `draft`),
   rating and note. These rows contain customer text: redact personal data, then turn real
   failures into cases in `packages/evals/datasets/`, with the fix, so the same mistake cannot
   return unnoticed.
4. The evaluation gates then protect the fix on every change.

## Before real traffic

These are known gaps, not footnotes:

- **Live model not exercised.** The evaluation suites have only run against the offline stand-in
  model and embedder. Run them with `--profile gemini`, recalibrate `RETRIEVAL_MIN_RELEVANCE`
  with `make eval-sweep`, and replace the provisional Gemini thresholds with measured ones.
- **No agent reply channel.** An agent can claim and resolve a handoff, but the reply to the
  customer goes out through whatever tool support already uses (email to the contact address, the
  helpdesk). Connect the handoff sink to it before staging customers into the pilot.
- **The CRM is a mock.** Integrating the real one means re-proving the scoping and audit
  guarantees with the same contract and evaluation suites.
- **Per-process rate limits.** One instance only, or a shared limiter.
- **No retention job and no verified contact email.** Decide retention; consider verifying the
  contact address before acting on it.
- **English only.** Escalation rules, injection heuristics and sample documents are English.
