"""Test doubles shared across suites."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from argon2 import PasswordHasher

from support_assistant.adapters.clock import SystemClock
from support_assistant.adapters.embeddings.hashing import HashingEmbedder
from support_assistant.adapters.loaders import default_loaders
from support_assistant.adapters.memory.chunkstore import InMemoryChunkStore
from support_assistant.adapters.security.passwords import Argon2PasswordHasher
from support_assistant.application.ingestion import (
    IngestDocument,
    IngestionSettings,
    LoaderRegistry,
)
from support_assistant.application.ports.llm import (
    LLMDone,
    LLMEvent,
    LLMRequest,
    TextDelta,
    ToolCall,
    Usage,
)
from support_assistant.application.rerank import LexicalReranker
from support_assistant.application.retrieval import RetrievalService
from support_assistant.domain.crm import CRMData
from support_assistant.domain.errors import UpstreamUnavailable


def text_turn(text: str, *, usage: Usage | None = None) -> list[LLMEvent]:
    return [TextDelta(text), LLMDone(usage=usage or Usage(10, 5))]


def tool_turn(*calls: ToolCall, preamble: str = "") -> list[LLMEvent]:
    events: list[LLMEvent] = [TextDelta(preamble)] if preamble else []
    events.append(LLMDone(tool_calls=tuple(calls), usage=Usage(10, 5), provider_payload="payload"))
    return events


class ScriptedLLM:
    """Replays a fixed list of turns and records every request it received."""

    def __init__(self, turns: list[list[LLMEvent] | Exception]) -> None:
        self._turns = list(turns)
        self.requests: list[LLMRequest] = []

    def stream(self, request: LLMRequest) -> Iterator[LLMEvent]:
        self.requests.append(request)
        turn = self._turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        yield from turn


def failing_llm() -> ScriptedLLM:
    return ScriptedLLM([UpstreamUnavailable("down")])


def fake_clock(now: Any) -> Callable[[], Any]:
    return lambda: now


SAMPLE_DIR = Path(__file__).resolve().parents[3] / "data" / "sample_docs"
CRM_SEED = Path(__file__).resolve().parents[3] / "data" / "seed" / "crm.json"


def crm_data() -> CRMData:
    return CRMData.from_json(json.loads(CRM_SEED.read_text(encoding="utf-8")))


def make_ingest(store: InMemoryChunkStore, max_bytes: int = 25 * 2**20) -> IngestDocument:
    return IngestDocument(
        LoaderRegistry(default_loaders()),
        HashingEmbedder(),
        store,
        SystemClock(),
        IngestionSettings(max_bytes=max_bytes),
    )


def service(store: InMemoryChunkStore) -> RetrievalService:
    return RetrievalService(store, HashingEmbedder(), LexicalReranker())


class FakeClock:
    """Controllable clock implementing the Clock port."""

    def __init__(self, start: datetime | None = None) -> None:
        self._now = start or datetime(2026, 1, 5, 9, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self._now

    def advance(self, **kwargs: float) -> None:
        self._now += timedelta(**kwargs)


def fast_hasher() -> Argon2PasswordHasher:
    """Argon2id with minimal cost so unit tests stay quick (production uses the defaults)."""
    return Argon2PasswordHasher(PasswordHasher(time_cost=1, memory_cost=8, parallelism=1))
