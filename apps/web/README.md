# Chat UI

React 19, Vite, TypeScript, Tailwind v4 and shadcn/ui (components in `src/components/ui`).

```bash
npm ci
npm run dev        # http://localhost:5173, proxies /v1 to the API (VITE_API_TARGET, default :8000)
npm run typecheck && npm run lint && npm test && npm run build
```

## Design notes

- **Same-origin in development.** The dev server proxies `/v1`, so the HttpOnly session cookie is
  never exposed to scripts and no CORS is involved. In production serve the build and the API from
  one origin (or set `VITE_API_BASE` and add the origin to the API's `ALLOWED_ORIGINS`).
- **Streaming.** `src/api/stream.ts` reads the `POST /v1/chat/stream` SSE response with `fetch`
  (EventSource cannot POST). The parser tolerates arbitrary chunk boundaries, unknown events and
  malformed frames. `src/state/chat.ts` is a pure reducer, tested without a DOM.
- **No HTML from the model.** `src/lib/richtext.tsx` builds React nodes for a small markdown subset
  and links `[n]` markers only when they match a real citation. There is no
  `dangerouslySetInnerHTML` anywhere.
- **Identity.** A conversation belongs to whoever started it, so signing in or out starts a fresh
  one. The conversation id lives in `sessionStorage` (cleared with the tab); the session itself is
  only the cookie.
- **Human handoff.** "Talk to a human" calls the escalate endpoint (or asks in words when no
  conversation exists yet). Anonymous visitors are asked for an email; the banner shows expected
  response time from the server.
- **Agent desk** (`#/agent`, staff roles only in the UI and enforced again by the API): queue by
  urgency, transcript, claim/resolve, and thumbs up/down on AI answers.
