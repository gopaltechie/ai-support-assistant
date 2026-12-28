"""Document loaders, one per file format."""

from __future__ import annotations

from support_assistant.adapters.loaders.legacy import LegacyOfficeLoader
from support_assistant.adapters.loaders.odf import OdfLoader
from support_assistant.adapters.loaders.office import DocxLoader, PptxLoader, XlsxLoader
from support_assistant.adapters.loaders.pdf import PdfLoader
from support_assistant.adapters.loaders.rtf import RtfLoader
from support_assistant.adapters.loaders.text import (
    CsvLoader,
    HtmlLoader,
    MarkdownLoader,
    PlainTextLoader,
)
from support_assistant.application.ports.retrieval import DocumentLoader


def default_loaders() -> list[DocumentLoader]:
    return [
        PdfLoader(),
        DocxLoader(),
        PptxLoader(),
        XlsxLoader(),
        LegacyOfficeLoader(),
        OdfLoader(),
        RtfLoader(),
        HtmlLoader(),
        MarkdownLoader(),
        PlainTextLoader(),
        CsvLoader(),
    ]
