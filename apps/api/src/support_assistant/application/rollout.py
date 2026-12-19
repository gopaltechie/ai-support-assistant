"""Which conversations the assistant serves during a staged rollout."""

from __future__ import annotations

import hashlib
from uuid import UUID


def in_rollout(conversation_id: UUID, percent: int) -> bool:
    """Stable per conversation: the same id always gets the same answer, so raising the share
    only ever adds conversations and nobody flips between the assistant and a person mid-chat."""
    if percent >= 100:
        return True
    if percent <= 0:
        return False
    bucket = int.from_bytes(hashlib.sha256(conversation_id.bytes).digest()[:4], "big") % 100
    return bucket < percent
