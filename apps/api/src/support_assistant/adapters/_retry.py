"""Shared retry helper for network adapters."""

from __future__ import annotations

import time
from collections.abc import Callable

from support_assistant.domain.errors import UpstreamUnavailable

RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})


def is_transient(error: Exception, status: int | None = None) -> bool:
    code = status if status is not None else getattr(error, "code", None)
    return code in RETRYABLE_STATUS or isinstance(error, TimeoutError | ConnectionError)


def call_with_retry[T](
    operation: Callable[[], T],
    *,
    attempts: int = 4,
    base_delay: float = 0.5,
    sleep: Callable[[float], None] = time.sleep,
    status_of: Callable[[Exception], int | None] = lambda e: getattr(e, "code", None),
    service: str = "upstream service",
) -> T:
    """Run `operation`, retrying transient failures with exponential backoff."""
    last: Exception | None = None
    for attempt in range(attempts):
        try:
            return operation()
        except Exception as error:
            last = error
            status = status_of(error)
            transient = status in RETRYABLE_STATUS or isinstance(
                error, TimeoutError | ConnectionError
            )
            if not transient:
                raise UpstreamUnavailable(f"The {service} rejected the request") from error
            if attempt < attempts - 1:
                sleep(base_delay * 2**attempt)
    raise UpstreamUnavailable(f"The {service} is temporarily unavailable") from last
