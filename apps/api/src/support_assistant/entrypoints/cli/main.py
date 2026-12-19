"""Command-line interface: ingest documents and ask questions without the HTTP layer."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from support_assistant.agent.orchestrator import FinalEvent, StatusEvent, TokenEvent
from support_assistant.application.accounts import provision_user
from support_assistant.application.context import RequestContext
from support_assistant.application.ingest_directory import ingest_directory
from support_assistant.container import Container, build_container
from support_assistant.domain.accounts import Role
from support_assistant.domain.crm import CRMData
from support_assistant.observability.logging import configure_logging


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="support-assistant")
    sub = parser.add_subparsers(dest="command", required=True)

    ingest = sub.add_parser("ingest", help="ingest every supported file under a directory")
    ingest.add_argument("directory", type=Path)

    ask = sub.add_parser("ask", help="ask a question as an anonymous visitor")
    ask.add_argument("question")

    sub.add_parser("docs", help="list ingested documents")

    crm = sub.add_parser("seed-crm", help="load the mock CRM dataset (replaces existing data)")
    crm.add_argument("--file", type=Path, default=Path("../../data/seed/crm.json"))

    seed = sub.add_parser("seed-users", help="create development accounts from a JSON file")
    seed.add_argument("--file", type=Path, default=Path("../../data/seed/users.json"))
    return parser


def _seed_crm(container: Container, path: Path) -> int:
    if container.settings.is_production:
        print("error: refusing to load mock CRM data in production", file=sys.stderr)
        return 2
    if not path.is_file():
        print(f"error: {path} not found", file=sys.stderr)
        return 2
    data = CRMData.from_json(json.loads(path.read_text(encoding="utf-8")))
    container.crm_loader.load(data)
    print(
        f"loaded {len(data.customers)} customers, {len(data.orders)} orders, "
        f"{len(data.subscriptions)} subscriptions, {len(data.tickets)} tickets"
    )
    return 0


def _seed_users(container: Container, path: Path) -> int:
    if container.settings.is_production:
        print("error: refusing to seed development accounts in production", file=sys.stderr)
        return 2
    if not path.is_file():
        print(f"error: {path} not found", file=sys.stderr)
        return 2
    entries = json.loads(path.read_text(encoding="utf-8"))["users"]
    for entry in entries:
        user = provision_user(
            container.users,
            container.hasher,
            username=entry["username"],
            password=entry["password"],
            role=Role(entry["role"]),
            display_name=entry.get("display_name", ""),
            customer_id=entry.get("customer_id"),
        )
        print(f"seeded {user.role.value:<8} {user.username}")
    return 0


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

    if args.command == "seed-crm":
        return _seed_crm(container, args.file)

    if args.command == "seed-users":
        return _seed_users(container, args.file)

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
