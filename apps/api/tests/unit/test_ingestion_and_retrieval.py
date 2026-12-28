from __future__ import annotations

import pytest

from support_assistant.adapters.memory.chunkstore import InMemoryChunkStore
from support_assistant.application.ingestion import audience_from_path
from support_assistant.application.retrieval import reciprocal_rank_fusion
from support_assistant.domain.documents import Audience, DocumentStatus, RetrievedChunk
from tests.fakes import make_ingest, service

PUBLIC = frozenset({Audience.PUBLIC})
CUSTOMER = frozenset({Audience.PUBLIC, Audience.CUSTOMER})


# --------------------------------------------------------------------------- ingestion
def test_ingest_then_unchanged_then_new_version() -> None:
    store = InMemoryChunkStore()
    ingest = make_ingest(store)
    first = ingest.execute("a.md", b"# A\n\nFirst version of the text.")
    again = ingest.execute("a.md", b"# A\n\nFirst version of the text.")
    changed = ingest.execute("a.md", b"# A\n\nSecond version of the text.")
    assert (first.status, again.status, changed.status) == ("ingested", "unchanged", "ingested")
    assert (first.version, changed.version) == (1, 2)
    assert changed.document_id == first.document_id
    assert len(store.list_documents()) == 1


def test_changing_audience_reingests() -> None:
    store = InMemoryChunkStore()
    ingest = make_ingest(store)
    ingest.execute("a.md", b"Some text for the file.", audience=Audience.PUBLIC)
    result = ingest.execute("a.md", b"Some text for the file.", audience=Audience.INTERNAL)
    assert result.status == "ingested"
    assert store.get_document_by_source("a.md").audience is Audience.INTERNAL  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("filename", "data", "message"),
    [
        ("a.exe", b"MZ", "Unsupported file type"),
        ("empty.txt", b"", "empty"),
        ("blank.txt", b"   \n  ", "No extractable text"),
        ("bad.pdf", b"garbage", "not a readable PDF"),
    ],
)
def test_failures_are_reported_and_recorded(filename: str, data: bytes, message: str) -> None:
    store = InMemoryChunkStore()
    result = make_ingest(store).execute(filename, data)
    assert result.status == "failed" and message in (result.error or "")
    (record,) = store.list_documents()
    assert record.status is DocumentStatus.FAILED


def test_oversized_file_is_rejected() -> None:
    result = make_ingest(InMemoryChunkStore(), max_bytes=10).execute("a.txt", b"x" * 11)
    assert result.status == "failed" and "limit" in (result.error or "")


def test_failed_reingest_keeps_previous_good_version() -> None:
    store = InMemoryChunkStore()
    ingest = make_ingest(store)
    ingest.execute("a.pdf.txt", b"Good content that is searchable.")
    # Same source path, but now unparseable: the old version must stay active.
    result = ingest.execute("a.exe", b"junk", source_path="a.pdf.txt")
    assert result.status == "failed"
    record = store.get_document_by_source("a.pdf.txt")
    assert record is not None and record.status is DocumentStatus.ACTIVE and record.version == 1


@pytest.mark.parametrize(
    ("relative", "audience"),
    [
        ("faq.md", Audience.PUBLIC),
        ("internal/playbook.md", Audience.INTERNAL),
        ("Internal/playbook.md", Audience.INTERNAL),
        ("customer/rewards.md", Audience.CUSTOMER),
        ("docs/internal/x.md", Audience.PUBLIC),
    ],
)
def test_audience_from_folder_convention(relative: str, audience: Audience) -> None:
    from pathlib import PurePath

    assert audience_from_path(PurePath(relative)) is audience


def test_sample_corpus_ingests_every_format(sample_store: InMemoryChunkStore) -> None:
    formats = {d.format for d in sample_store.list_documents()}
    assert {
        "pdf",
        "docx",
        "pptx",
        "xlsx",
        "odt",
        "ods",
        "odp",
        "rtf",
        "html",
        "txt",
        "md",
        "csv",
    } <= formats


# --------------------------------------------------------------------------- retrieval
@pytest.mark.parametrize(
    ("question", "expected_source"),
    [
        ("How long do I have to return a Lumio Hub?", "returns-policy.md"),
        ("Do you ship to Canada?", "shipping-faq.html"),
        ("What does a solid red light on the hub mean?", "troubleshooting-guide.odt"),
        ("How long is the hardware warranty?", "warranty-policy.pdf"),
        ("What are your support hours?", "support-hours.rtf"),
        ("How many days does privacy data deletion take?", "privacy-policy.txt"),
        ("Which promo code gives free shipping?", "holiday-promo-terms.csv"),
        ("Does Lumio work with Apple HomeKit?", "device-compatibility.ods"),
        ("What is the price of the Lumio Cam?", "device-price-list.xlsx"),
        ("Can I create a geofencing scene?", "app-features.odp"),
    ],
)
def test_expected_source_is_in_top_five(
    sample_store: InMemoryChunkStore, question: str, expected_source: str
) -> None:
    result = service(sample_store).search(question, PUBLIC)
    assert expected_source in [c.source_path for c in result.chunks]


def test_unrelated_question_abstains(sample_store: InMemoryChunkStore) -> None:
    result = service(sample_store).search("What is the capital of France?", PUBLIC)
    assert not result.confident


def test_internal_documents_are_never_retrievable(sample_store: InMemoryChunkStore) -> None:
    question = "What is the manager refund approval limit and verification phrase?"
    everyone = frozenset(Audience)  # even if a caller asked for it, chat contexts never do
    leaked = service(sample_store).search(question, everyone)
    assert any(c.source_path.startswith("internal/") for c in leaked.considered)
    for audiences in (PUBLIC, CUSTOMER):
        result = service(sample_store).search(question, audiences)
        assert not any(c.source_path.startswith("internal/") for c in result.considered)


def test_customer_documents_need_a_verified_audience(sample_store: InMemoryChunkStore) -> None:
    question = "How many Lumio Rewards points for a credit?"
    anonymous = service(sample_store).search(question, PUBLIC)
    verified = service(sample_store).search(question, CUSTOMER)
    assert not any(c.source_path.startswith("customer/") for c in anonymous.considered)
    assert any(c.source_path.startswith("customer/") for c in verified.chunks)


def _hit(identifier: int, **scores: float) -> RetrievedChunk:
    from uuid import UUID

    return RetrievedChunk(
        chunk_id=UUID(int=identifier),
        document_id=UUID(int=0),
        document_title="d",
        source_path="d",
        text="t",
        **scores,
    )


def test_reciprocal_rank_fusion_combines_and_dedupes() -> None:
    vector = [_hit(1, vector_score=0.9), _hit(2, vector_score=0.5)]
    keyword = [_hit(2, keyword_score=3.0), _hit(3, keyword_score=1.0)]
    fused = reciprocal_rank_fusion(vector, keyword)
    assert [c.chunk_id.int for c in fused] == [2, 1, 3]  # chunk 2 appears in both lists
    assert fused[0].vector_score == 0.5 and fused[0].keyword_score == 3.0


def test_empty_query_and_empty_audience_return_nothing(sample_store: InMemoryChunkStore) -> None:
    svc = service(sample_store)
    assert not svc.search("   ", PUBLIC).confident
    assert not svc.search("returns", frozenset()).confident
