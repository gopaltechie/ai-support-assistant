"""One contract, every ChunkStore adapter: swapping implementations must be safe."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import text

from support_assistant.adapters.embeddings.hashing import HashingEmbedder
from support_assistant.adapters.memory.chunkstore import InMemoryChunkStore
from support_assistant.adapters.persistence.database import create_db_engine
from support_assistant.adapters.vectorstore.pgvector import PgVectorChunkStore
from support_assistant.application.ports.retrieval import ChunkStore
from support_assistant.domain.documents import (
    Audience,
    Chunk,
    DocumentRecord,
    DocumentStatus,
    EmbeddedChunk,
)

EMBEDDER = HashingEmbedder(768)
PUBLIC = {Audience.PUBLIC}


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.integration)])
def store(request: pytest.FixtureRequest) -> Iterator[ChunkStore]:
    if request.param == "memory":
        yield InMemoryChunkStore()
        return
    url: str = request.getfixturevalue("db_url")
    engine = create_db_engine(url)
    with engine.begin() as connection:
        connection.execute(text("TRUNCATE documents CASCADE"))
    yield PgVectorChunkStore(engine)
    engine.dispose()


def record(
    source: str, *, audience: Audience = Audience.PUBLIC, version: int = 1, chunks: int = 1
) -> DocumentRecord:
    return DocumentRecord(
        id=uuid4(),
        source_path=source,
        title=source.rsplit(".", 1)[0].title(),
        format="md",
        content_hash=f"hash-{source}-{version}",
        audience=audience,
        version=version,
        status=DocumentStatus.ACTIVE,
        chunk_count=chunks,
        ingested_at=datetime.now(UTC),
    )


def embedded(*texts: str, locator: str | None = None) -> list[EmbeddedChunk]:
    return [
        EmbeddedChunk(
            Chunk(i, body, ("Heading", f"Part {i}"), locator), EMBEDDER.embed_documents([body])[0]
        )
        for i, body in enumerate(texts)
    ]


def put(
    store: ChunkStore, source: str, *texts: str, audience: Audience = Audience.PUBLIC
) -> DocumentRecord:
    return store.replace_document(
        record(source, audience=audience, chunks=len(texts)), embedded(*texts)
    )


def test_roundtrip_and_listing(store: ChunkStore) -> None:
    saved = put(store, "returns.md", "Returns are accepted within thirty days of delivery.")
    fetched = store.get_document_by_source("returns.md")
    assert fetched is not None and fetched.id == saved.id and fetched.version == 1
    assert [d.source_path for d in store.list_documents()] == ["returns.md"]
    assert store.get_document_by_source("missing.md") is None


def test_replace_swaps_chunks_atomically_and_bumps_version(store: ChunkStore) -> None:
    first = put(store, "a.md", "old unique zebra content")
    updated = store.replace_document(
        replace(first, version=2, content_hash="new"), embedded("new unique giraffe content")
    )
    assert updated.version == 2
    assert store.keyword_search("zebra", 5, PUBLIC) == []
    assert [h.text for h in store.keyword_search("giraffe", 5, PUBLIC)] == [
        "new unique giraffe content"
    ]


def test_vector_search_ranks_the_closest_chunk_first(store: ChunkStore) -> None:
    put(store, "ship.md", "Standard shipping takes three to five business days.")
    put(store, "warranty.md", "The hardware warranty covers manufacturing defects for two years.")
    hits = store.vector_search(EMBEDDER.embed_query("how long is the warranty"), 5, PUBLIC)
    assert hits[0].source_path == "warranty.md"
    assert 0.0 <= hits[0].vector_score <= 1.0 and hits[0].vector_score > hits[1].vector_score


def test_keyword_search_matches_on_any_informative_term(store: ChunkStore) -> None:
    put(store, "ship.md", "Express shipping costs fourteen dollars.")
    put(store, "other.md", "Completely unrelated gardening advice.")
    hits = store.keyword_search("what does express delivery cost?", 5, PUBLIC)
    assert [h.source_path for h in hits] == ["ship.md"]
    assert hits[0].keyword_score > 0


def test_keyword_search_ignores_stopword_only_and_hostile_queries(store: ChunkStore) -> None:
    put(store, "a.md", "Some searchable text.")
    assert store.keyword_search("what is the", 5, PUBLIC) == []
    assert store.keyword_search("'; DROP TABLE documents; -- & | !", 5, PUBLIC) == []
    assert store.get_document_by_source("a.md") is not None


def test_audience_filter_applies_to_both_searches(store: ChunkStore) -> None:
    put(store, "public.md", "Public facts about quokka policy.")
    put(store, "customer.md", "Customer facts about quokka rewards.", audience=Audience.CUSTOMER)
    put(store, "internal.md", "Internal facts about quokka refunds.", audience=Audience.INTERNAL)
    query_vector = EMBEDDER.embed_query("quokka")

    def sources(audiences: set[Audience]) -> tuple[set[str], set[str]]:
        vector = {h.source_path for h in store.vector_search(query_vector, 10, audiences)}
        keyword = {h.source_path for h in store.keyword_search("quokka", 10, audiences)}
        return vector, keyword

    assert sources({Audience.PUBLIC}) == ({"public.md"}, {"public.md"})
    both = {"public.md", "customer.md"}
    assert sources({Audience.PUBLIC, Audience.CUSTOMER}) == (both, both)
    assert sources(set()) == (set(), set())


def test_hits_carry_location_metadata(store: ChunkStore) -> None:
    store.replace_document(
        record("g.md"), embedded("Geofencing runs a scene on arrival.", locator="slide 3")
    )
    (hit,) = store.keyword_search("geofencing", 5, PUBLIC)
    assert hit.heading_path == ("Heading", "Part 0") and hit.locator == "slide 3"
    assert hit.location == "Heading > Part 0, slide 3" and hit.document_title == "G"


def test_failed_documents_are_listed_but_never_searchable(store: ChunkStore) -> None:
    failed = DocumentRecord(
        id=uuid4(), source_path="bad.pdf", title="Bad", format="pdf", content_hash="h",
        audience=Audience.PUBLIC, version=0, status=DocumentStatus.FAILED, chunk_count=0,
        ingested_at=datetime.now(UTC), error="not a readable PDF",
    )  # fmt: skip
    store.record_failure(failed)
    listed = store.list_documents()
    assert listed[0].status is DocumentStatus.FAILED and listed[0].error == "not a readable PDF"
    assert store.keyword_search("bad", 5, PUBLIC) == []


def test_record_failure_never_overwrites_a_good_document(store: ChunkStore) -> None:
    put(store, "a.md", "Good content about marmots.")
    store.record_failure(
        DocumentRecord(
            id=uuid4(),
            source_path="a.md",
            title="A",
            format="md",
            content_hash="x",
            audience=Audience.PUBLIC,
            version=0,
            status=DocumentStatus.FAILED,
            chunk_count=0,
            ingested_at=datetime.now(UTC),
            error="boom",
        )  # fmt: skip
    )
    kept = store.get_document_by_source("a.md")
    assert kept is not None and kept.status is DocumentStatus.ACTIVE
    assert store.keyword_search("marmots", 5, PUBLIC)


def test_delete_removes_document_and_chunks(store: ChunkStore) -> None:
    saved = put(store, "gone.md", "Ephemeral content about axolotls.")
    assert store.delete_document(saved.id) is True
    assert store.delete_document(saved.id) is False
    assert store.keyword_search("axolotls", 5, PUBLIC) == []
    assert store.list_documents() == []
