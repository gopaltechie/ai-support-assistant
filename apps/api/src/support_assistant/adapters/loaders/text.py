"""Plain text, Markdown, CSV and HTML loaders."""

from __future__ import annotations

import csv
import io
import re

from bs4 import BeautifulSoup, Tag

from support_assistant.adapters.loaders.common import (
    SectionBuilder,
    clean,
    markdown_table,
    row_groups,
    stem,
)
from support_assistant.domain.documents import ParsedDocument, Section
from support_assistant.domain.errors import ValidationFailed

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")


def decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeError:
            continue
    return data.decode("latin-1")


class PlainTextLoader:
    extensions = frozenset({".txt", ".text", ".log"})

    def load(self, data: bytes, filename: str) -> ParsedDocument:
        text = decode(data)
        sections = (Section(text.strip()),) if text.strip() else ()
        return ParsedDocument(stem(filename), sections)


class MarkdownLoader:
    extensions = frozenset({".md", ".markdown"})

    def load(self, data: bytes, filename: str) -> ParsedDocument:
        builder = SectionBuilder()
        title: str | None = None
        paragraph: list[str] = []
        in_fence = False

        def flush() -> None:
            builder.add("\n".join(paragraph))
            paragraph.clear()

        for raw in decode(data).splitlines():
            if _FENCE.match(raw):
                in_fence = not in_fence
                paragraph.append(raw)
                continue
            match = None if in_fence else _HEADING.match(raw)
            if match:
                flush()
                level, heading = len(match.group(1)), match.group(2)
                title = title or (heading if level == 1 else None)
                builder.heading(level, heading)
            elif not raw.strip() and not in_fence:
                flush()
            else:
                paragraph.append(raw)
        flush()
        return ParsedDocument(title or stem(filename), builder.build())


class CsvLoader:
    extensions = frozenset({".csv", ".tsv"})

    def load(self, data: bytes, filename: str) -> ParsedDocument:
        text = decode(data)
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel_tab if filename.lower().endswith(".tsv") else csv.excel
        rows = [r for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]
        if not rows:
            raise ValidationFailed("CSV file has no rows")
        name = stem(filename)
        sections = tuple(
            Section(table, (name,), f"rows {first}-{last}")
            for first, last, table in row_groups(rows)
        )
        return ParsedDocument(name, sections)


_SKIP_TAGS = {"script", "style", "nav", "footer", "header", "aside", "noscript", "form", "svg"}
_BLOCK_TEXT = {"p", "pre", "blockquote", "dd", "dt", "figcaption", "summary"}


class HtmlLoader:
    extensions = frozenset({".html", ".htm", ".xhtml"})

    def load(self, data: bytes, filename: str) -> ParsedDocument:
        soup = BeautifulSoup(decode(data), "html.parser")
        for tag in soup.find_all(_SKIP_TAGS):
            tag.decompose()
        builder = SectionBuilder()
        root = soup.body or soup
        self._walk(root, builder)
        heading = soup.find("h1")
        title_tag = soup.title.get_text(strip=True) if soup.title else ""
        title = (
            title_tag or (heading.get_text(" ", strip=True) if heading else "") or stem(filename)
        )
        return ParsedDocument(title, builder.build())

    def _walk(self, element: Tag, builder: SectionBuilder) -> None:
        for child in element.children:
            if not isinstance(child, Tag):
                continue
            name = child.name.lower()
            if len(name) == 2 and name[0] == "h" and name[1] in "123456":
                builder.heading(int(name[1]), child.get_text(" ", strip=True))
            elif name in _BLOCK_TEXT:
                builder.add(child.get_text(" ", strip=True))
            elif name in ("ul", "ol"):
                items = [li.get_text(" ", strip=True) for li in child.find_all("li")]
                builder.add("\n".join(f"- {item}" for item in items if item))
            elif name == "table":
                rows = [
                    [cell.get_text(" ", strip=True) for cell in row.find_all(["th", "td"])]
                    for row in child.find_all("tr")
                ]
                builder.add(markdown_table([r for r in rows if any(r)]))
            else:
                self._walk(child, builder)
        if element.name in ("li", "td", "th"):
            return
        # Bare text directly inside a container (e.g. <div>text</div>).
        direct = clean(" ".join(str(c) for c in element.children if not isinstance(c, Tag)).strip())
        if direct and element.name in ("div", "section", "article", "main", "body", "span"):
            builder.add(direct)
