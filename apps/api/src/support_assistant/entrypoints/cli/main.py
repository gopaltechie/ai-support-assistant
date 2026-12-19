"""Command-line interface: ingest documents and ask questions without the HTTP layer."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from support_assistant.agent.orchestrator import FinalEvent, StatusEvent, TokenEvent
from support_assistant.application.context import RequestContext
from support_assistant.application.ingest_directory import ingest_directory
from support_assistant.container import build_container
from support_assistant.observability.logging import configure_logging


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="support-assistant")
    sub = parser.add_subparsers(dest="command", required=True)

    ingest = sub.add_parser("ingest", help="ingest every supported file under a directory")
    ingest.add_argument("directory", type=Path)

    ask = sub.add_parser("ask", help="ask a question as an anonymous visitor")
    ask.add_argument("question")

    sub.add_parser("docs", help="list ingested documents")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    container = build_container()
    configure_logging("WARNING")

    if args.command == "ingest":
        if not args.directory.is_dir():
            print(f"error: {args.directory} is not a directory", file=sys.stderr)
            return 2
        report = ingest_directory(args.directory, container.ingest)
        for outcome in report.results:
            detail = f"{outcome.chunks} chunks" if outcome.status != "failed" else outcome.error
            print(f"{outcome.status:<10} {outcome.source_path}  ({detail})")
            for warning in outcome.warnings:
                print(f"{'':<10} warning: {warning}")
        for name in report.skipped:
            print(f"{'skipped':<10} {name}  (unsupported file type)")
        print(
            f"\n{report.count('ingested')} ingested, {report.count('unchanged')} unchanged, "
            f"{report.count('failed')} failed, {len(report.skipped)} skipped"
        )
        return 0 if report.ok else 1

    if args.command == "docs":
        for doc in container.chunk_store.list_documents():
            print(f"{doc.status.value:<7} v{doc.version} {doc.audience.value:<8} {doc.source_path}")
        return 0

    result = None
    for event in container.orchestrator.run(RequestContext(request_id="cli"), [], args.question):
        if isinstance(event, StatusEvent):
            print(f"[{event.text}]", file=sys.stderr)
        elif isinstance(event, TokenEvent):
            pass  # the final text is printed once, after validation
        elif isinstance(event, FinalEvent):
            result = event.result
    if result is None:
        return 1
    print(result.text)
    for citation in result.citations:
        print(f"  [{citation.index}] {citation.document_title} - {citation.location}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
