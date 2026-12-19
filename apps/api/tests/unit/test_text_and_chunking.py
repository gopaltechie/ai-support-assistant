from __future__ import annotations

import pytest

from support_assistant.application.chunking import ChunkingConfig, chunk_document
from support_assistant.domain.documents import ParsedDocument, Section
from support_assistant.domain.text import content_tokens, normalize_token


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("returns", "return"),
        ("returning", "return"),
        ("shipped", "ship"),
        ("shipping", "ship"),
        ("price", "pric"),
        ("pricing", "pric"),
        ("devices", "devic"),
        ("device", "devic"),
        ("policies", "policy"),
        ("glass", "glass"),
    ],
)
def test_normalize_token(raw: str, expected: str) -> None:
    assert normalize_token(raw) == expected


def test_content_tokens_drop_stopwords_and_stem() -> None:
    assert content_tokens("How long do I have to return my Hubs?") == ["return", "hub"]


def _doc(*sections: Section) -> ParsedDocument:
    return ParsedDocument("Doc", tuple(sections))


def test_chunks_keep_heading_path_and_locator() -> None:
    doc = _doc(Section("Body text.", ("Returns", "Window"), "page 2"))
    (chunk,) = chunk_document(doc)
    assert chunk.heading_path == ("Returns", "Window")
    assert chunk.locator == "page 2"
    assert chunk.embedding_text("Doc").startswith("Doc > Returns > Window\n")


def test_sections_are_never_merged_across_locators() -> None:
    doc = _doc(
        Section("First page text.", (), "page 1"), Section("Second page text.", (), "page 2")
    )
    assert [c.locator for c in chunk_document(doc)] == ["page 1", "page 2"]


def test_long_section_is_split_with_overlap_and_ordinals() -> None:
    paragraphs = [f"Paragraph {i}. " + "word " * 60 for i in range(12)]
    doc = _doc(Section("\n\n".join(paragraphs)))
    chunks = chunk_document(doc, ChunkingConfig(max_chars=800, min_chars=100, overlap_chars=400))
    assert len(chunks) > 3
    assert [c.ordinal for c in chunks] == list(range(len(chunks)))
    assert all(len(c.text) <= 800 + 400 for c in chunks)
    # Overlap: the last paragraph of a chunk reappears at the start of the next one.
    assert chunks[0].text.split("\n\n")[-1] in chunks[1].text


def test_unbroken_run_is_hard_split() -> None:
    chunks = chunk_document(_doc(Section("x" * 5000)), ChunkingConfig(max_chars=1000))
    assert len(chunks) == 5
    assert all(len(c.text) <= 1000 for c in chunks)


def test_small_trailing_chunk_is_merged() -> None:
    config = ChunkingConfig(max_chars=500, min_chars=200, overlap_chars=0)
    doc = _doc(Section("a" * 450 + "\n\n" + "b" * 100))
    assert len(chunk_document(doc, config)) == 1


def test_empty_document_has_no_chunks() -> None:
    assert chunk_document(_doc()) == []
