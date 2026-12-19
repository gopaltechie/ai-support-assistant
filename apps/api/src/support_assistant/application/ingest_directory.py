"""Batch ingestion of a folder tree."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from support_assistant.application.ingestion import IngestDocument, audience_from_path
from support_assistant.domain.documents import IngestResult


@dataclass(slots=True)
class IngestReport:
    results: list[IngestResult] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    def count(self, status: str) -> int:
        return sum(1 for r in self.results if r.status == status)

    @property
    def ok(self) -> bool:
        return self.count("failed") == 0


def ingest_directory(root: Path, ingest: IngestDocument) -> IngestReport:
    """Ingest every supported file under `root`.

    Audience comes from the top-level folder (`internal/`, `customer/`; otherwise public).
    Unsupported files are listed in `skipped`, never silently ignored.
    """
    report = IngestReport()
    supported = ingest.supported_extensions
    for path in sorted(p for p in root.rglob("*") if p.is_file() and not p.name.startswith(".")):
        relative = path.relative_to(root)
        if path.suffix.lower() not in supported:
            report.skipped.append(relative.as_posix())
            continue
        report.results.append(
            ingest.execute(
                path.name,
                path.read_bytes(),
                audience=audience_from_path(relative),
                source_path=relative.as_posix(),
            )
        )
    return report
