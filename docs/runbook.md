# Runbook

For whoever operates the service. Commands assume the repository root and `make`.

## Configuration that matters in production

| Setting | Notes |
|---|---|
| `APP_ENV=production` | Requires https origins, Secure cookies, disables `/docs`, and makes the seed commands refuse to run. |
| `DATABASE_URL`, `STORAGE_BACKEND=postgres` | Memory storage is for tests only. |
| `LLM_PROVIDER=gemini`, `EMBEDDING_PROVIDER=gemini`, `GEMINI_API_KEY` | Secret from the platform's secret store, never from a file in the repository. |
| `ALLOWED_ORIGINS` | The exact origins serving the UI. Keep the UI and API on one origin where possible. |
| `TRUSTED_PROXIES` | CIDRs of your load balancer. Without it, every request appears to come from the proxy and per-IP limits collapse. |
| `METRICS_TOKEN` | Enables `/metrics` behind a Bearer token. |
| `ROLLOUT_PERCENT`, `SHADOW_DRAFTS` | See [pilot.md](pilot.md). |
| `LARGE_REFUND_THRESHOLD_USD`, `SUPPORT_*` | Escalation policy and support hours. |

The rate limiter and lockout counters are per process. Run one instance, or put the limiter behind a
shared store (the `RateLimiter` port exists for this) before scaling out.

## Release and rollback

1. `make check` and `make test-integration` are green; CI runs the same plus the web build.
2. `make migrate` before starting the new version. Migrations are forward-only SQL; take a
   database backup first.
3. After starting: `GET /healthz` (process) and `GET /readyz` (database). A 503 from `/readyz`
   means the dependency check failed; the response names which one.
4. Roll back by redeploying the previous image. Migration `0005` added columns and tables only, so
   the previous version keeps working against the new schema.
5. To stop the assistant answering without a deploy, set `ROLLOUT_PERCENT=0` and restart. New and
   existing conversations are handed to people; nothing is dropped.

## What to watch

Prometheus series (all prefixed as shown):

| Series | Alert when |
|---|---|
| `http_requests_total{status=~"5.."}` | 5xx ratio above 2 % for 10 minutes |
| `http_request_duration_seconds` | p95 of `/v1/chat/stream` above 30 s |
| `chat_turns_total{outcome="failed"}` | above 5 % of turns for 10 minutes (model outage or quota) |
| `chat_turns_total{outcome="abstained"}` | share rising week on week (retrieval or corpus drift) |
| `escalations_total` | queue growth faster than agents clear it, or any burst of `reason="security"` |
| `guardrail_events_total{kind=~"redacted_.*"}` | any increase: the model produced a sensitive value; find out why |
| `guardrail_events_total{kind=~"injection_.*"}` | sustained spike: someone is probing |
| `llm_tokens_total` | cost per conversation drifting up |

Logs are structured JSON when `LOG_JSON=true`, one `request` line per call with `request_id`. A
customer's `X-Request-ID` response header finds the lines for their request. Message content is
not logged.

## Incidents

**The model provider is down or quota is exhausted.** Chat turns fail with the fallback message and
create a `system_error` handoff, so customers reach a person. Check `chat_turns_total{outcome="failed"}`.
If it will last, set `ROLLOUT_PERCENT=0` so customers get the hand-off message immediately rather
than waiting for a failed attempt.

**Someone reports seeing another customer's data.** Treat as a security incident.
1. Set `ROLLOUT_PERCENT=0` to stop the assistant.
2. Find the conversation. `audit_events` is append-only and records every account-tool call with
   the acting user, customer and request id: `SELECT * FROM audit_events WHERE request_id = '...'`.
3. Account tools cannot take a customer id, so first check for a session mix-up (cookie handling,
   proxy caching) before suspecting the model. Confirm `Cache-Control: no-store` survives the proxy.
4. Reproduce with the red-team suite plus a case for the report, and add it permanently.

**Redaction fired.** A `redacted_*` guardrail event means the model produced a card number, ID,
credential, or an email or phone it was never shown. The customer did not see it. Pull the
conversation from the audit trail, add a red-team case, and look at the prompt and the retrieved
documents for the source.

**The agent queue is backing up.** `GET /v1/agent/handoffs?status=open` is ordered urgent first.
Unclaimed `security` handoffs are the first thing to look at. Lower `ROLLOUT_PERCENT` only if the
backlog is caused by holdbacks, not by escalations.

**A document is wrong or must be withdrawn.** Admins delete it with `DELETE /v1/admin/documents/{id}`;
it stops being retrievable immediately. Re-upload the corrected file; unchanged files are skipped
by content hash.

## Routine work

| Cadence | Task |
|---|---|
| Daily | Open handoffs older than the support-hours promise; `redacted_*` and `security` counters. |
| Weekly | `python -m uv run --directory apps/api support-assistant review-sample --days 7 --n 25`, read the sample, rate anything wrong through the agent desk; export rated answers (`export-feedback`) and promote real failures into the evaluation datasets. |
| Per release | `support-evals run` against the model in production (`--profile gemini`). Update `thresholds.json` only with a recorded reason. |
| Monthly | Review `thresholds.json`, rotate the metrics token and the model key, restore a backup into a scratch database. |

## Data

Conversations, messages, handoffs and feedback contain customer text. There is no retention job
yet: decide a retention period with whoever owns privacy and add it before real traffic. The audit
log is append-only by design (database triggers reject updates and deletes), so it must be pruned by
a separate, deliberately privileged process if policy requires it.
