"""PDF loader (PyMuPDF): headings by font size, tables as Markdown, OCR fallback."""

from __future__ import annotations

import statistics
from typing import Any

import pymupdf

from support_assistant.adapters.loaders.common import SectionBuilder, markdown_table, stem
from support_assistant.domain.documents import ParsedDocument
from support_assistant.domain.errors import ValidationFailed

MIN_PAGE_CHARS = 20


def _block_text(block: dict[str, Any]) -> tuple[str, float]:
    """Return (text, largest font size) for a text block."""
    lines: list[str] = []
    size = 0.0
    for line in block.get("lines", []):
        spans = line.get("spans", [])
        text = "".join(s.get("text", "") for s in spans).strip()
        if text:
            lines.append(text)
            size = max(size, *(float(s.get("size", 0)) for s in spans))
    return " ".join(lines), size


class PdfLoader:
    extensions = frozenset({".pdf"})

    def load(self, data: bytes, filename: str) -> ParsedDocument:
        try:
            document: Any = pymupdf.open(stream=data, filetype="pdf")
        except Exception as error:
            raise ValidationFailed("File is not a readable PDF") from error
        with document:
            if document.needs_pass:
                raise ValidationFailed("PDF is password protected")
            pages = [self._read_page(page) for page in document]
            metadata_title = (document.metadata or {}).get("title") or ""

        # Body font size = median size weighted by amount of text.
        weighted = [
            size for blocks, _ in pages for text, size in blocks for _ in range(len(text) // 40 + 1)
        ]
        body_size = statistics.median(weighted or [11.0])
        heading_sizes = sorted(
            {
                round(size, 1)
                for blocks, _ in pages
                for text, size in blocks
                if self._is_heading(text, size, body_size)
            },
            reverse=True,
        )
        builder = SectionBuilder()
        warnings: list[str] = []
        for number, (blocks, tables) in enumerate(pages, start=1):
            builder.locator(f"page {number}")
            if not blocks and not tables:
                warnings.append(f"page {number}: no text found (scanned page? OCR needs Tesseract)")
            for text, size in blocks:
                if self._is_heading(text, size, body_size):
                    level = min(heading_sizes.index(round(size, 1)) + 1, 3)
                    builder.heading(level, text)
                else:
                    builder.add(text)
            for table in tables:
                builder.add(table)
        title = metadata_title.strip() or builder.first_heading or stem(filename)
        return ParsedDocument(title, builder.build(), tuple(warnings))

    @staticmethod
    def _is_heading(text: str, size: float, body_size: float) -> bool:
        return size >= body_size * 1.15 and len(text) <= 120 and not text.endswith((".", ","))

    def _read_page(self, page: Any) -> tuple[list[tuple[str, float]], list[str]]:
        tables: list[str] = []
        table_rects: list[Any] = []
        try:
            for table in page.find_tables().tables:
                rows = [[c or "" for c in row] for row in table.extract()]
                if len(rows) > 1:
                    tables.append(markdown_table(rows))
                    table_rects.append(pymupdf.Rect(table.bbox))
        except Exception:  # table detection is best-effort
            tables, table_rects = [], []

        blocks: list[tuple[str, float]] = []
        for block in page.get_text("dict").get("blocks", []):
            if block.get("type") != 0:
                continue
            if any(pymupdf.Rect(block["bbox"]).intersects(rect) for rect in table_rects):
                continue
            text, size = _block_text(block)
            if text:
                blocks.append((text, size))

        if sum(len(t) for t, _ in blocks) < MIN_PAGE_CHARS and not tables and page.get_images():
            blocks = self._ocr(page)
        return blocks, tables

    @staticmethod
    def _ocr(page: Any) -> list[tuple[str, float]]:
        try:
            textpage = page.get_textpage_ocr(language="eng", dpi=200, full=True)
            text = page.get_text("text", textpage=textpage)
        except Exception:  # Tesseract not installed
            return []
        return [(p.strip(), 0.0) for p in text.split("\n\n") if p.strip()]
