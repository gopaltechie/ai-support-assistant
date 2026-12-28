"""In-process sliding-window rate limiter.

Correct for a single process. A multi-instance deployment needs a shared store (Redis); the
`RateLimiter` port is the seam for that (see the production notes in docs/architecture.md).
"""

from __future__ import annotations

import math
import threading
from collections import deque

from support_assistant.application.ports.accounts import RateDecision
from support_assistant.application.ports.clock import Clock

_MAX_KEYS = 50_000  # bound memory under key-spraying attacks


class InMemoryRateLimiter:
    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._events: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, *, limit: int, window_seconds: int) -> RateDecision:
        now = self._clock.now().timestamp()
        horizon = now - window_seconds
        with self._lock:
            if len(self._events) >= _MAX_KEYS and key not in self._events:
                self._evict(horizon)
            events = self._events.setdefault(key, deque())
            while events and events[0] <= horizon:
                events.popleft()
            if len(events) >= limit:
                return RateDecision(False, max(1, math.ceil(events[0] + window_seconds - now)))
            events.append(now)
            return RateDecision(True)

    def _evict(self, horizon: float) -> None:
        stale = [k for k, v in self._events.items() if not v or v[-1] <= horizon]
        for key in stale:
            del self._events[key]
        if len(self._events) >= _MAX_KEYS:  # still full: drop the oldest half
            for key in list(self._events)[: _MAX_KEYS // 2]:
                del self._events[key]
