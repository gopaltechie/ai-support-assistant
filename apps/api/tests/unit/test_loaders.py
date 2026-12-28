from __future__ import annotations

import io

import pymupdf
import pytest
from docx import Document as WordDocument
from pptx import Presentation

from support_assistant.adapters.loaders import default_loaders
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
from support_assistant.application.chunking import chunk_document
from support_assistant.application.ingestion import LoaderRegistry
from support_assistant.domain.errors import UnsupportedDocument, ValidationFailed
from tests.fakes import SAMPLE_DIR


def test_markdown_headings_and_code_fences() -> None:
    data = b"# Guide\n\nIntro text.\n\n## Setup\n\n```\n# not a heading\n```\n\nDone."
    doc = MarkdownLoader().load(data, "guide.md")
    assert doc.title == "Guide"
    assert [s.heading_path for s in doc.sections] == [("Guide",), ("Guide", "Setup")]
    assert "# not a heading" in doc.sections[1].text


def test_plain_text_decodes_cp1252() -> None:
    doc = PlainTextLoader().load("caf\u00e9 policy".encode("cp1252"), "notes.txt")
    assert "caf\u00e9" in doc.sections[0].text


def test_csv_groups_rows_and_repeats_header() -> None:
    rows = "\n".join(["sku,price"] + [f"S{i},{i}" for i in range(100)])
    doc = CsvLoader().load(rows.encode(), "prices.csv")
    assert len(doc.sections) == 3
    assert all(s.text.splitlines()[0] == "| sku | price |" for s in doc.sections)
    assert doc.sections[0].locator == "rows 2-41"


def test_empty_csv_is_rejected() -> None:
    with pytest.raises(ValidationFailed):
        CsvLoader().load(b"\n\n", "empty.csv")


def test_html_drops_script_nav_footer_and_keeps_structure() -> None:
    html = (
        b"<html><head><title>FAQ</title></head><body><nav>menu</nav><script>x()</script>"
        b"<h1>FAQ</h1><h2>Shipping</h2><p>Ships in 3 days.</p><ul><li>One</li><li>Two</li></ul>"
        b"<table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>2</td></tr></table>"
        b"<footer>legal</footer></body></html>"
    )
    doc = HtmlLoader().load(html, "faq.html")
    text = "\n".join(s.text for s in doc.sections)
    assert doc.title == "FAQ"
    assert "menu" not in text and "x()" not in text and "legal" not in text
    assert "- One" in text and "| A | B |" in text
    assert any(s.heading_path == ("FAQ", "Shipping") for s in doc.sections)


def test_docx_headings_tables_and_lists() -> None:
    word = WordDocument()
    word.add_heading("Plans", level=1)
    word.add_paragraph("Intro.")
    word.add_heading("Pricing", level=2)
    table = word.add_table(rows=2, cols=2)
    table.rows[0].cells[0].text, table.rows[0].cells[1].text = "Plan", "Price"
    table.rows[1].cells[0].text, table.rows[1].cells[1].text = "Basic", "$5"
    word.add_paragraph("Item", style="List Bullet")
    buffer = io.BytesIO()
    word.save(buffer)
    doc = DocxLoader().load(buffer.getvalue(), "plans.docx")
    pricing = next(s for s in doc.sections if s.heading_path == ("Plans", "Pricing"))
    assert "| Plan | Price |" in pricing.text and "| Basic | $5 |" in pricing.text
    assert "- Item" in pricing.text


def test_pptx_slides_notes_and_locators() -> None:
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = "LED colors"
    slide.placeholders[1].text_frame.text = "Blue means pairing"
    slide.notes_slide.notes_text_frame.text = "Mention the app"
    buffer = io.BytesIO()
    deck.save(buffer)
    doc = PptxLoader().load(buffer.getvalue(), "deck.pptx")
    (section,) = doc.sections
    assert section.locator == "slide 1" and section.heading_path == ("LED colors",)
    assert "Blue means pairing" in section.text and "Speaker notes: Mention the app" in section.text


def test_pdf_detects_headings_and_pages() -> None:
    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_textbox(pymupdf.Rect(72, 72, 540, 120), "Warranty", fontsize=24, fontname="hebo")
    page.insert_textbox(
        pymupdf.Rect(72, 130, 540, 300),
        "The warranty lasts two years from the delivery date and covers defects.",
        fontsize=11,
    )
    doc = PdfLoader().load(pdf.tobytes(), "warranty.pdf")
    assert any(s.heading_path == ("Warranty",) and s.locator == "page 1" for s in doc.sections)
    assert "two years" in " ".join(s.text for s in doc.sections)


def test_pdf_without_text_warns_instead_of_failing() -> None:
    pdf = pymupdf.open()
    pdf.new_page()
    doc = PdfLoader().load(pdf.tobytes(), "blank.pdf")
    assert doc.sections == () and "page 1" in doc.warnings[0]


def test_corrupt_pdf_is_rejected() -> None:
    with pytest.raises(ValidationFailed):
        PdfLoader().load(b"not a pdf", "bad.pdf")


def test_xlsx_sheets_are_sections_with_row_locators() -> None:
    import openpyxl

    workbook = openpyxl.Workbook()
    workbook.active.title = "Devices"
    workbook.active.append(["SKU", "Price"])
    workbook.active.append(["LH-100", 79])
    buffer = io.BytesIO()
    workbook.save(buffer)
    doc = XlsxLoader().load(buffer.getvalue(), "prices.xlsx")
    (section,) = doc.sections
    assert section.heading_path == ("Devices",)
    assert section.locator == "sheet Devices, rows 2-2"
    assert "| LH-100 | 79 |" in section.text


def test_rtf_text_extraction_and_validation() -> None:
    doc = RtfLoader().load(rb"{\rtf1\ansi Hello \b world\b0.\par}", "note.rtf")
    assert "Hello" in doc.sections[0].text
    with pytest.raises(ValidationFailed):
        RtfLoader().load(b"plain", "note.rtf")


def test_odf_rejects_non_zip() -> None:
    with pytest.raises(ValidationFailed):
        OdfLoader().load(b"nope", "x.odt")


class _FakeConverter:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload
        self.calls: list[tuple[str, str]] = []

    def convert(self, data: bytes, filename: str, target_extension: str) -> bytes:
        self.calls.append((filename, target_extension))
        return self.payload


def test_legacy_office_converts_then_parses() -> None:
    word = WordDocument()
    word.add_heading("Old policy", level=1)
    word.add_paragraph("Converted from .doc")
    buffer = io.BytesIO()
    word.save(buffer)
    converter = _FakeConverter(buffer.getvalue())
    doc = LegacyOfficeLoader(converter).load(b"binary", "old.doc")
    assert converter.calls == [("old.doc", "docx")]
    assert "Converted from .doc" in doc.sections[0].text


def test_legacy_office_without_libreoffice_is_a_clear_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from support_assistant.adapters.loaders.legacy import SofficeConverter

    monkeypatch.setattr(SofficeConverter, "_find", staticmethod(lambda: None))
    loader = LegacyOfficeLoader(SofficeConverter())
    with pytest.raises(UnsupportedDocument, match="LibreOffice"):
        loader.load(b"x", "old.xls")


def test_registry_rejects_unknown_extension() -> None:
    registry = LoaderRegistry(default_loaders())
    with pytest.raises(UnsupportedDocument, match=r"\.exe"):
        registry.for_filename("virus.exe")


def test_registry_covers_all_required_formats() -> None:
    required = {
        ".pdf", ".docx", ".doc", ".xlsx", ".xls", ".pptx", ".ppt", ".odt", ".ods", ".odp",
        ".rtf", ".html", ".txt", ".md", ".csv",
    }  # fmt: skip
    assert required <= LoaderRegistry(default_loaders()).extensions


@pytest.mark.skipif(not SAMPLE_DIR.exists(), reason="sample documents not generated")
def test_every_sample_document_parses_and_chunks() -> None:
    registry = LoaderRegistry(default_loaders())
    files = [p for p in SAMPLE_DIR.rglob("*") if p.is_file()]
    assert len(files) >= 14
    for path in files:
        parsed = registry.for_filename(path.name).load(path.read_bytes(), path.name)
        assert chunk_document(parsed), f"no chunks from {path.name}"
