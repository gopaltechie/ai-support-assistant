# Security model

## Identity

- **Anonymous visitors** may use the chat and are answered from public documents only.
- **Customers** sign in with a username and password. Only the authentication use case
  (`application/auth.py`) can mint a `VerifiedCustomer`; a test fails the build if any other module
  references the minting function. No tool exposed to the model accepts a customer identifier
  ([ADR 0004](adr/0004-server-side-identity-binding.md)).
- **Agents and admins** are staff accounts. They never receive a customer identity, so staff cannot
  read customer data through the customer tools.
- Internal documents are never retrievable through the chat for any caller, including admins.

## Authentication

| Control | Behaviour |
|---|---|
| Password storage | Argon2id; hashes upgraded transparently on login when parameters change |
| Password policy | 12-128 characters at provisioning; no self-registration |
| Failure responses | One message for unknown user, wrong password, locked and disabled accounts; a verification is always performed (decoy hash) so timing does not reveal which |
| Lockout | 5 failures lock the account for 15 minutes; failures while locked do not extend the lock |
| Throttling | Sliding-window limits per IP and per username on login; per user or IP on chat |
| Input bounds | Credentials over 128 characters are not hashed |

## Sessions

Random 256-bit tokens in an `HttpOnly`, `SameSite=Strict` cookie (`Secure` everywhere except local
development). The server stores only the SHA-256 of the token. Sessions end after 30 minutes idle
or 8 hours absolute, on logout, and immediately when the account is disabled.

## Customer data access

- Every `CRMClient` method requires a `VerifiedCustomer`; queries filter on the identity inside it
  and nowhere else. A foreign order id returns the same "not found" as a missing one.
- The model sees five tools (`get_my_profile`, `get_my_orders`, `get_order_status`,
  `get_my_subscription`, `get_my_tickets`). None has a customer or user parameter; a test fails if
  one is added. Anonymous callers are not even offered them, and a call for one returns
  "Unknown tool".
- Data is minimised before it reaches the model: no address, phone or payment details, and the
  email is masked. Free text from records (ticket subjects) is stripped of markup and control
  characters so it cannot close the data envelope or pose as an instruction.
- Every access writes an audit event (actor, customer, action, resource, outcome, request and
  conversation ids; never field values). The log is append-only in Postgres: triggers reject
  `UPDATE`, `DELETE` and `TRUNCATE`. If the event cannot be written, the data is not returned.

## Browser protections

- Cross-site state-changing requests are rejected (`Origin` allowlist, plus `Sec-Fetch-Site`),
  on top of `SameSite=Strict` and JSON-only bodies.
- CORS trusts only configured origins and allows credentials for them alone. Production refuses
  non-HTTPS origins at startup.
- Every response carries `nosniff`, `frame-ancestors 'none'`, `no-store` and a strict referrer policy.

## Data isolation

- A conversation belongs to the account that created it. Anyone else, including the anonymous
  visitor and other customers, receives the same `404` as for a conversation that does not exist.
- A conversation started anonymously cannot be adopted after signing in, so unauthenticated history
  never mixes into an authenticated session.

## Administration

Document upload and deletion require the admin role. File names are reduced to their final path
component and hidden files are refused. Size is capped while reading, not after.

## Agent desk

The queue, transcripts and feedback endpoints require the `agent` or `admin` role, enforced in
`HandoffDesk` rather than only in the route. Reading a transcript, claiming and resolving each write
an audit event naming the agent and the customer. Customers can only escalate, read the status of
and add contact details to their own conversations; other conversations return `404`. See
`docs/escalation.md`.

## Seeding

`support-assistant seed-users` creates development accounts from `data/seed/users.json` and refuses
to run when `APP_ENV=production`. Those credentials exist for local use only.

## Known limits

- The rate limiter is per process. Multiple instances need a shared store behind the same port.
- The client IP is the socket peer. Behind a reverse proxy, configure a trusted-proxy list before
  relying on per-IP limits.
- The CRM is a mock backed by seeded tables. A real integration replaces `CRMClient`; the scoping
  and audit guarantees must be re-proven against it with the same contract and eval suites.
- Handoff contact emails are unverified free text and are stored unencrypted.
- Prompt-injection red-team suites and output PII filtering arrive in phase 7.
