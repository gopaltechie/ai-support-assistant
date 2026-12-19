# ADR 0004: Server-side identity binding for customer data

Status: accepted

## Context
The assistant can read customer records through tools the model calls. A model can be manipulated by user text, retrieved documents or CRM content (prompt injection). If the model chooses which customer to look up, a cross-customer data leak is one successful injection away.

## Decision
- Authentication produces a server-side session; only the auth use case can mint a `VerifiedCustomer` value.
- CRM port methods require a `VerifiedCustomer`. Tool schemas exposed to the model contain **no** customer identifier parameter; the orchestrator closes over the verified identity of the current request.
- Anonymous sessions cannot construct the type, so account tools are not even offered to the model.
- Every CRM read is written to an append-only audit log.
- Documents and CRM payloads are passed to the model as quoted data, never as instructions.

## Alternatives considered
- **Pass `customer_id` as a tool argument and validate it:** relies on a check that must be remembered at every call site.
- **Prompt-only instructions ("only use the current user's ID"):** not a security control.

## Consequences
- A cross-customer read is not expressible through the model's tool surface.
- Security tests assert this structurally (tool schemas, type construction) and behaviourally (red-team cases in the eval suite).
