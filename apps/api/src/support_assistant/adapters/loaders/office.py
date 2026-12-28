"""Word, PowerPoint and Excel loaders (OOXML)."""

from __future__ import annotations

import io
from typing import Any

import openpyxl
from docx import Document as WordDocument
from docx.table import Table as WordTable
from docx.text.paragraph import Paragraph
from pptx import Presentation

from support_assistant.adapters.loaders.common import (
    MAX_ROWS_PER_SHEET,
    SectionBuilder,
    markdown_table,
    row_groups,
    stem,
)
from support_assistant.domain.documents import ParsedDocument, Section
from support_assistant.domain.errors import ValidationFailed


class DocxLoader:
    extensions = frozenset({".docx", ".docm", ".dotx"})

    def load(self, data: bytes, filename: str) -> ParsedDocument:
        try:
            document = WordDocument(io.BytesIO(data))
        except Exception as error:
            raise ValidationFailed("File is not a readable Word document") from error

        builder = SectionBuilder()
        for child in document.element.body.iterchildren():
            tag = child.tag.rsplit("}", 1)[-1]
            if tag == "p":
                self._paragraph(Paragraph(child, document), builder)
            elif tag == "tbl":
                rows = [
                    [cell.text for cell in row.cells] for row in WordTable(child, document).rows
                ]
                builder.add(markdown_table([r for r in rows if any(c.strip() for c in r)]))
        title = (document.core_properties.title or "").strip() or builder.first_heading
        return ParsedDocument(title or stem(filename), builder.build())

    @staticmethod
    def _paragraph(paragraph: Paragraph, builder: SectionBuilder) -> None:
        text = paragraph.text
        style = (paragraph.style.name if paragraph.style is not None else "") or ""
        if style == "Title":
            builder.heading(1, text)
        elif style.startswith("Heading ") and style[8:].isdigit():
            builder.heading(min(int(style[8:]), 6), text)
        elif style.startswith("List") and text.strip():
            builder.add(f"- {text.strip()}")
        else:
            builder.add(text)


class PptxLoader:
    extensions = frozenset({".pptx", ".pptm", ".potx"})

    def load(self, data: bytes, filename: str) -> ParsedDocument:
        try:
            deck = Presentation(io.BytesIO(data))
        except Exception as error:
            raise ValidationFailed("File is not a readable PowerPoint file") from error

        builder = SectionBuilder()
        for number, slide in enumerate(deck.slides, start=1):
            builder.locator(f"slide {number}")
            title_shape = slide.shapes.title
            title = title_shape.text_frame.text.strip() if title_shape is not None else ""
            builder.heading(1, title or f"Slide {number}")
            for shape in slide.shapes:
                if shape is title_shape:
                    continue
                self._shape(shape, builder)
            if slide.has_notes_slide:
                notes = slide.notes_slide.notes_text_frame.text.strip()
                if notes:
                    builder.add(f"Speaker notes: {notes}")
        core_title = (deck.core_properties.title or "").strip()
        return ParsedDocument(core_title or stem(filename), builder.build())

    def _shape(self, shape: Any, builder: SectionBuilder) -> None:
        if getattr(shape, "has_table", False) and shape.has_table:
            rows = [[cell.text for cell in row.cells] for row in shape.table.rows]
            builder.add(markdown_table(rows))
        elif getattr(shape, "has_text_frame", False) and shape.has_text_frame:
            lines = [p.text.strip() for p in shape.text_frame.paragraphs if p.text.strip()]
            builder.add("\n".join(f"- {line}" if len(lines) > 1 else line for line in lines))
        elif hasattr(shape, "shapes"):  # group shape
            for inner in shape.shapes:
                self._shape(inner, builder)


class XlsxLoader:
    extensions = frozenset({".xlsx", ".xlsm", ".xltx"})

    def load(self, data: bytes, filename: str) -> ParsedDocument:
        try:
            workbook = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception as error:
            raise ValidationFailed("File is not a readable Excel workbook") from error

        sections: list[Section] = []
        warnings: list[str] = []
        with_workbook = workbook
        for sheet in with_workbook.worksheets:
            rows: list[list[str]] = []
            for values in sheet.iter_rows(values_only=True):
                cells = ["" if v is None else str(v) for v in values]
                if any(c.strip() for c in cells):
                    rows.append(cells)
                if len(rows) >= MAX_ROWS_PER_SHEET:
                    warnings.append(f"sheet {sheet.title}: truncated at {MAX_ROWS_PER_SHEET} rows")
                    break
            sections.extend(
                Section(table, (sheet.title,), f"sheet {sheet.title}, rows {first}-{last}")
                for first, last, table in row_groups(rows)
            )
        workbook.close()
        return ParsedDocument(stem(filename), tuple(sections), tuple(warnings))
