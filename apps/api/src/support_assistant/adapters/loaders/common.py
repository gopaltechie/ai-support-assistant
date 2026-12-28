"""Helpers shared by the format loaders."""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from pathlib import PurePath

from support_assistant.domain.documents import Section

_WHITESPACE = re.compile(r"[ \t\r\f\v]+")
ROWS_PER_GROUP = 40
MAX_ROWS_PER_SHEET = 20_000


def clean(text: str) -> str:
    """Collapse runs of spaces and tabs; keep line breaks."""
    return "\n".join(_WHITESPACE.sub(" ", line).strip() for line in text.splitlines()).strip()


def stem(filename: str) -> str:
    return PurePath(filename).stem.replace("_", " ").replace("-", " ").strip() or filename


class SectionBuilder:
    """Accumulates text under a heading stack and a locator, emitting `Section`s."""

    def __init__(self) -> None:
        self._sections: list[Section] = []
        self._stack: list[tuple[int, str]] = []
        self._buffer: list[str] = []
        self._locator: str | None = None

    @property
    def first_heading(self) -> str | None:
        return next((s.heading_path[0] for s in self._sections if s.heading_path), None) or (
            self._stack[0][1] if self._stack else None
        )

    def _flush(self) -> None:
        text = "\n\n".join(self._buffer).strip()
        self._buffer = []
        if text:
            self._sections.append(
                Section(text, tuple(title for _, title in self._stack), self._locator)
            )

    def heading(self, level: int, text: str) -> None:
        text = clean(text).replace("\n", " ")
        if not text:
            return
        self._flush()
        while self._stack and self._stack[-1][0] >= level:
            self._stack.pop()
        self._stack.append((level, text))

    def locator(self, value: str | None) -> None:
        if value != self._locator:
            self._flush()
            self._locator = value

    def add(self, text: str) -> None:
        text = clean(text)
        if text:
            self._buffer.append(text)

    def build(self) -> tuple[Section, ...]:
        self._flush()
        return tuple(self._sections)


def markdown_table(rows: Sequence[Sequence[str]]) -> str:
    """Render rows (first row = header) as a Markdown table."""
    if not rows:
        return ""
    width = max(len(r) for r in rows)

    def cell(value: str) -> str:
        return clean(value).replace("\n", " ").replace("|", "\\|")

    def line(row: Sequence[str]) -> str:
        padded = [cell(c) for c in row] + [""] * (width - len(row))
        return "| " + " | ".join(padded) + " |"

    header, *body = rows
    return "\n".join([line(header), "|" + " --- |" * width, *(line(r) for r in body)])


def row_groups(
    rows: Sequence[Sequence[str]], size: int = ROWS_PER_GROUP
) -> Iterator[tuple[int, int, str]]:
    """Yield (first_row, last_row, markdown) with the header row repeated in every group.

    Row numbers are 1-based and count the header as row 1.
    """
    if not rows:
        return
    header, body = rows[0], rows[1:]
    if not body:
        yield 1, 1, markdown_table([header])
        return
    for start in range(0, len(body), size):
        group = body[start : start + size]
        yield start + 2, start + 1 + len(group), markdown_table([header, *group])
