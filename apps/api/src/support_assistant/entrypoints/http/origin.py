"""CSRF defence for cookie sessions: reject cross-site state-changing requests.

Layered with SameSite=Strict cookies and JSON-only bodies. A browser always attaches `Origin` to
cross-site unsafe requests, so a present-but-unlisted Origin is refused. Requests with no Origin
(curl, server-to-server, tests) carry no ambient browser credentials, so they pass, unless the
browser says it is cross-site via Sec-Fetch-Site.
"""

from __future__ import annotations

import json

from starlette.types import ASGIApp, Receive, Scope, Send

_UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


class OriginCheckMiddleware:
    def __init__(self, app: ASGIApp, allowed_origins: list[str]) -> None:
        self.app = app
        self._allowed = {o.rstrip("/").lower() for o in allowed_origins}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in _UNSAFE:
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        origin = headers.get("origin")
        fetch_site = headers.get("sec-fetch-site")
        blocked = (origin is not None and origin.rstrip("/").lower() not in self._allowed) or (
            origin is None and fetch_site in {"cross-site", "same-site"}
        )
        if not blocked:
            await self.app(scope, receive, send)
            return
        body = json.dumps(
            {
                "type": "urn:problem:origin_not_allowed",
                "title": "Origin Not Allowed",
                "status": 403,
                "detail": "Cross-site requests are not permitted.",
                "code": "origin_not_allowed",
            }
        ).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 403,
                "headers": [
                    (b"content-type", b"application/problem+json"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
