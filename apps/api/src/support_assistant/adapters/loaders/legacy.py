"""Legacy binary Office formats (.doc, .xls, .ppt): converted with headless LibreOffice."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path, PurePath
from typing import Protocol

from support_assistant.adapters.loaders.office import DocxLoader, PptxLoader, XlsxLoader
from support_assistant.application.ports.retrieval import DocumentLoader
from support_assistant.domain.documents import ParsedDocument
from support_assistant.domain.errors import UnsupportedDocument, ValidationFailed

_TARGETS: dict[str, tuple[str, DocumentLoader]] = {
    ".doc": ("docx", DocxLoader()),
    ".xls": ("xlsx", XlsxLoader()),
    ".ppt": ("pptx", PptxLoader()),
}
_WINDOWS_PATHS = (
    r"C:\Program Files\LibreOffice\program\soffice.exe",
    r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
)


class Converter(Protocol):
    def convert(self, data: bytes, filename: str, target_extension: str) -> bytes: ...


class SofficeConverter:
    """Runs `soffice --headless --convert-to`. Absent LibreOffice yields a clear error."""

    def __init__(self, executable: str | None = None, timeout_seconds: int = 120) -> None:
        self._executable = executable or self._find()
        self._timeout = timeout_seconds

    @staticmethod
    def _find() -> str | None:
        found = shutil.which("soffice") or shutil.which("libreoffice")
        return found or next((p for p in _WINDOWS_PATHS if os.path.exists(p)), None)

    @property
    def available(self) -> bool:
        return self._executable is not None

    def convert(self, data: bytes, filename: str, target_extension: str) -> bytes:
        if self._executable is None:
            raise UnsupportedDocument(
                "Legacy Office files need LibreOffice ('soffice') installed to be converted"
            )
        with tempfile.TemporaryDirectory() as workdir:
            source = Path(workdir) / f"input{PurePath(filename).suffix.lower()}"
            source.write_bytes(data)
            profile = Path(workdir) / "profile"
            try:
                subprocess.run(  # noqa: S603
                    [
                        self._executable,
                        f"-env:UserInstallation={profile.as_uri()}",
                        "--headless",
                        "--convert-to",
                        target_extension,
                        "--outdir",
                        workdir,
                        str(source),
                    ],
                    check=True,
                    capture_output=True,
                    timeout=self._timeout,
                )
            except (subprocess.SubprocessError, OSError) as error:
                raise ValidationFailed("Conversion of the legacy Office file failed") from error
            converted = source.with_suffix(f".{target_extension}")
            if not converted.exists():
                raise ValidationFailed("Conversion of the legacy Office file produced no output")
            return converted.read_bytes()


class LegacyOfficeLoader:
    extensions = frozenset(_TARGETS)

    def __init__(self, converter: Converter | None = None) -> None:
        self._converter = converter or SofficeConverter()

    def load(self, data: bytes, filename: str) -> ParsedDocument:
        target, loader = _TARGETS[PurePath(filename).suffix.lower()]
        converted = self._converter.convert(data, filename, target)
        return loader.load(converted, f"{PurePath(filename).stem}.{target}")
