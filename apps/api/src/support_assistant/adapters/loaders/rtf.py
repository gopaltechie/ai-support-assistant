"""RTF loader."""

from __future__ import annotations

from striprtf.striprtf import rtf_to_text

from support_assistant.adapters.loaders.common import stem
from support_assistant.domain.documents import ParsedDocument, Section
from support_assistant.domain.errors import ValidationFailed


class RtfLoader:
    extensions = frozenset({".rtf"})

    def load(self, data: bytes, filename: str) -> ParsedDocument:
        raw = data.decode("latin-1")
        if not raw.lstrip().startswith("{\\rtf"):
            raise ValidationFailed("File is not a valid RTF document")
        text = rtf_to_text(raw, errors="ignore").strip()
        return ParsedDocument(stem(filename), (Section(text),) if text else ())
