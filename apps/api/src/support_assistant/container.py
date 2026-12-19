"""Composition root: the only place where ports are bound to adapters."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from sqlalchemy import Engine

from support_assistant.adapters.clock import SystemClock
from support_assistant.adapters.embeddings.gemini import GeminiEmbedder
from support_assistant.adapters.embeddings.hashing import HashingEmbedder
from support_assistant.adapters.llm.gemini import GeminiLLM
from support_assistant.adapters.llm.heuristic import HeuristicLLM
from support_assistant.adapters.loaders import default_loaders
from support_assistant.adapters.memory.chunkstore import InMemoryChunkStore
from support_assistant.adapters.persistence.database import create_db_engine, database_ready
from support_assistant.adapters.vectorstore.pgvector import PgVectorChunkStore
from support_assistant.agent.orchestrator import AgentSettings, Orchestrator
from support_assistant.agent.prompt_library import load_prompt
from support_assistant.agent.tools import SearchDocsTool, ToolRegistry
from support_assistant.application.ingestion import (
    IngestDocument,
    IngestionSettings,
    LoaderRegistry,
)
from support_assistant.application.ports.clock import Clock
from support_assistant.application.ports.llm import LLMClient
from support_assistant.application.ports.retrieval import ChunkStore, Embedder
from support_assistant.application.rerank import LexicalReranker
from support_assistant.application.retrieval import RetrievalService, RetrievalSettings
from support_assistant.config import Settings, get_settings

ReadinessCheck = Callable[[], bool]


@dataclass
class Container:
    settings: Settings
    clock: Clock
    llm: LLMClient
    embedder: Embedder
    chunk_store: ChunkStore
    loaders: LoaderRegistry
    retrieval: RetrievalService
    ingest: IngestDocument
    tools: ToolRegistry
    orchestrator: Orchestrator
    engine: Engine | None = None
    readiness_checks: dict[str, ReadinessCheck] = field(default_factory=dict)


def _secret(settings: Settings) -> str:
    # Settings validation guarantees the key exists whenever a Gemini provider is selected.
    return settings.gemini_api_key.get_secret_value() if settings.gemini_api_key else ""


def build_container(settings: Settings | None = None) -> Container:
    settings = settings or get_settings()
    clock = SystemClock()

    llm: LLMClient = (
        GeminiLLM(_secret(settings), settings.llm_model)
        if settings.llm_provider == "gemini"
        else HeuristicLLM()
    )
    embedder: Embedder = (
        GeminiEmbedder(_secret(settings), settings.embedding_model, settings.embedding_dim)
        if settings.embedding_provider == "gemini"
        else HashingEmbedder(settings.embedding_dim)
    )

    engine: Engine | None = None
    readiness: dict[str, ReadinessCheck] = {}
    chunk_store: ChunkStore
    if settings.storage_backend == "postgres":
        engine = create_db_engine(settings.database_url)
        chunk_store = PgVectorChunkStore(engine)
        readiness["database"] = lambda: database_ready(engine)
    else:
        chunk_store = InMemoryChunkStore()

    retrieval = RetrievalService(
        chunk_store,
        embedder,
        LexicalReranker(),
        RetrievalSettings(
            candidates=settings.retrieval_candidates,
            rerank_pool=settings.retrieval_rerank_pool,
            top_k=settings.retrieval_top_k,
            min_relevance=settings.retrieval_min_relevance,
        ),
    )
    loaders = LoaderRegistry(default_loaders())
    ingest = IngestDocument(
        loaders,
        embedder,
        chunk_store,
        clock,
        IngestionSettings(max_bytes=settings.max_upload_mb * 1024 * 1024),
    )
    tools = ToolRegistry([SearchDocsTool(retrieval)])
    orchestrator = Orchestrator(
        llm,
        tools,
        load_prompt("system"),
        AgentSettings(
            max_steps=settings.agent_max_steps,
            temperature=settings.llm_temperature,
            max_output_tokens=settings.llm_max_output_tokens,
            company_name=settings.company_name,
        ),
    )
    return Container(
        settings=settings,
        clock=clock,
        llm=llm,
        embedder=embedder,
        chunk_store=chunk_store,
        loaders=loaders,
        retrieval=retrieval,
        ingest=ingest,
        tools=tools,
        orchestrator=orchestrator,
        engine=engine,
        readiness_checks=readiness,
    )
