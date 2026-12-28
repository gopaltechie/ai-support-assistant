"""OpenDocument (.odt, .ods, .odp) loader using the standard library and defusedxml."""

from __future__ import annotations

import io
import zipfile
from pathlib import PurePath
from xml.etree.ElementTree import Element

from defusedxml import ElementTree

from support_assistant.adapters.loaders.common import (
    MAX_ROWS_PER_SHEET,
    SectionBuilder,
    clean,
    markdown_table,
    row_groups,
    stem,
)
from support_assistant.domain.documents import ParsedDocument, Section
from support_assistant.domain.errors import ValidationFailed

_NS = {
    "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
    "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
    "draw": "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0",
}
MAX_XML_BYTES = 80 * 1024 * 1024
MAX_REPEAT = 50


def _q(prefix: str, name: str) -> str:
    return f"{{{_NS[prefix]}}}{name}"


def _text(element: Element) -> str:
    parts: list[str] = []
    for node in element.iter():
        if node.tag == _q("text", "s"):
            parts.append(" ")
        elif node.tag == _q("text", "tab"):
            parts.append("\t")
        elif node.tag == _q("text", "line-break"):
            parts.append("\n")
        if node.text:
            parts.append(node.text)
        if node is not element and node.tail:
            parts.append(node.tail)
    return clean("".join(parts))


def _repeat(element: Element, attribute: str) -> int:
    try:
        return min(int(element.get(_q("table", attribute), "1")), MAX_REPEAT)
    except ValueError:
        return 1


def _table_rows(table: Element) -> list[list[str]]:
    rows: list[list[str]] = []
    for row in table.iter(_q("table", "table-row")):
        cells: list[str] = []
        for cell in row:
            if cell.tag in (_q("table", "table-cell"), _q("table", "covered-table-cell")):
                cells.extend([_text(cell)] * _repeat(cell, "number-columns-repeated"))
        while cells and not cells[-1]:
            cells.pop()
        if cells:
            rows.extend([cells] * _repeat(row, "number-rows-repeated"))
        if len(rows) >= MAX_ROWS_PER_SHEET:
            break
    return rows


class OdfLoader:
    extensions = frozenset({".odt", ".ods", ".odp", ".ott", ".ots", ".otp"})

    def load(self, data: bytes, filename: str) -> ParsedDocument:
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
            info = archive.getinfo("content.xml")
        except (zipfile.BadZipFile, KeyError) as error:
            raise ValidationFailed("File is not a readable OpenDocument file") from error
        if info.file_size > MAX_XML_BYTES:
            raise ValidationFailed("OpenDocument content is too large")
        root = ElementTree.fromstring(archive.read("content.xml"))
        body = root.find("office:body", _NS)
        if body is None:
            raise ValidationFailed("OpenDocument file has no body")

        kind = PurePath(filename).suffix.lower()[:4]
        if kind == ".ods" or body.find("office:spreadsheet", _NS) is not None:
            return self._spreadsheet(body, filename)
        if kind == ".odp" or body.find("office:presentation", _NS) is not None:
            return self._presentation(body, filename)
        return self._text_document(body, filename)

    def _text_document(self, body: Element, filename: str) -> ParsedDocument:
        builder = SectionBuilder()
        container = body.find("office:text", _NS)
        if container is not None:
            self._walk(container, builder)
        return ParsedDocument(builder.first_heading or stem(filename), builder.build())

    def _walk(self, parent: Element, builder: SectionBuilder) -> None:
        for child in parent:
            if child.tag == _q("text", "h"):
                level = int(child.get(_q("text", "outline-level"), "1") or 1)
                builder.heading(min(level, 6), _text(child))
            elif child.tag == _q("text", "p"):
                builder.add(_text(child))
            elif child.tag == _q("text", "list"):
                items = [_text(item) for item in child.iter(_q("text", "list-item"))]
                builder.add("\n".join(f"- {item}" for item in items if item))
            elif child.tag == _q("table", "table"):
                builder.add(markdown_table(_table_rows(child)))
            else:
                self._walk(child, builder)

    def _spreadsheet(self, body: Element, filename: str) -> ParsedDocument:
        sections: list[Section] = []
        for sheet in body.iter(_q("table", "table")):
            name = sheet.get(_q("table", "name"), "Sheet")
            rows = _table_rows(sheet)
            sections.extend(
                Section(table, (name,), f"sheet {name}, rows {first}-{last}")
                for first, last, table in row_groups(rows)
            )
        return ParsedDocument(stem(filename), tuple(sections))

    def _presentation(self, body: Element, filename: str) -> ParsedDocument:
        builder = SectionBuilder()
        for number, page in enumerate(body.iter(_q("draw", "page")), start=1):
            builder.locator(f"slide {number}")
            builder.heading(1, page.get(_q("draw", "name"), f"Slide {number}"))
            for paragraph in page.iter():
                if paragraph.tag in (_q("text", "p"), _q("text", "h")):
                    builder.add(_text(paragraph))
        return ParsedDocument(stem(filename), builder.build())
