from __future__ import annotations

from datetime import datetime
from typing import Protocol


class Clock(Protocol):
    """Source of time, injected so tests control it."""

    def now(self) -> datetime:
        """Current timezone-aware UTC time."""
        ...
