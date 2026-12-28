"""Structure-aware chunking: split by section, pack paragraphs, keep heading context."""

from __future__ import annotations

import re
from dataclasses import dataclass

from support_assistant.domain.documents import Chunk, ParsedDocument, Section

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_BLANK_LINES = re.compile(r"\n\s*\n")


@dataclass(frozen=True, slots=True)
class ChunkingConfig:
    max_chars: int = 1800  # roughly 450 tokens
    min_chars: int = 250
    overlap_chars: int = 200


def _split_oversized(paragraph: str, limit: int) -> list[str]:
    if len(paragraph) <= limit:
        return [paragraph]
    units = paragraph.split("\n") if "\n" in paragraph else _SENTENCE_END.split(paragraph)
    separator = "\n" if "\n" in paragraph else " "
    pieces: list[str] = []
    buffer = ""
    for unit in units:
        if len(unit) > limit:  # a single unbroken run: hard split
            if buffer:
                pieces.append(buffer)
                buffer = ""
            pieces.extend(unit[i : i + limit] for i in range(0, len(unit), limit))
            continue
        candidate = f"{buffer}{separator}{unit}" if buffer else unit
        if len(candidate) > limit:
            pieces.append(buffer)
            buffer = unit
        else:
            buffer = candidate
    if buffer:
        pieces.append(buffer)
    return pieces


def _chunk_section(section: Section, config: ChunkingConfig) -> list[str]:
    paragraphs = [p.strip() for p in _BLANK_LINES.split(section.text) if p.strip()]
    pieces = [piece for p in paragraphs for piece in _split_oversized(p, config.max_chars)]

    chunks: list[str] = []
    buffer = ""
    last_piece = ""
    for piece in pieces:
        candidate = f"{buffer}\n\n{piece}" if buffer else piece
        if buffer and len(candidate) > config.max_chars:
            chunks.append(buffer)
            carry = last_piece if len(last_piece) <= config.overlap_chars else ""
            buffer = f"{carry}\n\n{piece}" if carry else piece
        else:
            buffer = candidate
        last_piece = piece
    if buffer:
        chunks.append(buffer)

    if len(chunks) > 1 and len(chunks[-1]) < config.min_chars:
        merged = f"{chunks[-2]}\n\n{chunks[-1]}"
        if len(merged) <= config.max_chars * 1.2:
            chunks[-2:] = [merged]
    return chunks


def chunk_document(document: ParsedDocument, config: ChunkingConfig | None = None) -> list[Chunk]:
    config = config or ChunkingConfig()
    chunks: list[Chunk] = []
    for section in document.sections:
        for text in _chunk_section(section, config):
            chunks.append(
                Chunk(
                    ordinal=len(chunks),
                    text=text,
                    heading_path=section.heading_path,
                    locator=section.locator,
                )
            )
    return chunks
