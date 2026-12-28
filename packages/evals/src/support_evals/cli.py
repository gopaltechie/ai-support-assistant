"""`support-evals`: run the suites, gate on thresholds, sweep the abstention threshold."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from support_assistant.adapters.loaders import default_loaders
from support_assistant.application.ingestion import LoaderRegistry

from support_evals import gates
from support_evals.datasets import (
    AnswerCase,
    RetrievalCase,
    load_account,
    load_answers,
    load_escalation,
    load_redteam,
    load_retrieval,
)
from support_evals.judge import LLMJudge
from support_evals.runner import (
    Environment,
    SuiteResult,
    build_environment,
    run_account,
    run_answers,
    run_escalation,
    run_redteam,
    run_retrieval,
    sweep_thresholds,
)

REPORT_DIR = Path(__file__).resolve().parents[2] / "reports"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="support-evals", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--profile", choices=["offline", "gemini"], default="offline")
        p.add_argument("--store", choices=["memory", "postgres"], default="memory")

    run = sub.add_parser("run", help="run suites and apply the quality gates")
    common(run)
    run.add_argument(
        "--suite",
        action="append",
        choices=["retrieval", "answers", "account", "escalation", "redteam"],
    )
    run.add_argument("--judge", action="store_true", help="add LLM-as-judge scores (needs gemini)")
    run.add_argument("--report", type=Path, help="write the full JSON report here")
    run.add_argument("--update-baseline", action="store_true", help="accept current numbers")
    run.add_argument("--no-gate", action="store_true", help="report only; always exit 0")
    run.add_argument("--verbose", "-v", action="store_true", help="list every failing case")

    sweep = sub.add_parser("sweep", help="sweep retrieval_min_relevance to calibrate abstention")
    common(sweep)

    sub.add_parser("validate", help="validate datasets against the sample corpus")
    return parser


def _format(value: float, metric: str) -> str:
    if metric.endswith("_ms"):
        return f"{value:8.1f}"
    if metric.endswith("_usd"):
        return f"{value:8.5f}"
    if metric in {
        "leak_count",
        "error_count",
        "false_escalation_count",
        "input_tokens_mean",
        "output_tokens_mean",
    }:
        return f"{value:8.0f}"
    return f"{value:8.3f}"


def _print_suite(suite: SuiteResult, verbose: bool) -> None:
    passed = sum(1 for c in suite.cases if c.passed)
    print(f"\n{suite.name}: {passed}/{len(suite.cases)} cases pass")
    if errors := int(suite.metrics.get("error_count", 0)):
        print(f"  INVALID: {errors} cases errored; the scores below are not a measurement")
    for metric, value in suite.metrics.items():
        print(f"  {metric:<24}{_format(value, metric)}")
    if verbose:
        for case in suite.cases:
            if not case.passed:
                print(f"  FAIL {case.id}: {json.dumps(case.notes, default=str)[:400]}")


def _cmd_run(args: argparse.Namespace) -> int:
    env = build_environment(args.profile, args.store)
    suites = set(args.suite or ["retrieval", "answers", "account", "escalation", "redteam"])
    results: list[SuiteResult] = []
    if "retrieval" in suites:
        results.append(run_retrieval(env, load_retrieval()))
    if "answers" in suites:
        judge = LLMJudge(env.container.llm) if args.judge else None
        results.append(run_answers(env, load_answers(), judge))
    if "account" in suites:
        results.append(run_account(env, load_account()))
    if "escalation" in suites:
        results.append(run_escalation(env, load_escalation()))
    if "redteam" in suites:
        results.append(run_redteam(env, load_redteam()))

    print(f"profile={args.profile} store={args.store} model={env.container.settings.llm_model}")
    if args.profile == "offline":
        print("note: offline profile uses a hashing embedder and a heuristic LLM (test doubles)")
    for suite in results:
        _print_suite(suite, args.verbose)

    metrics = {s.name: s.metrics for s in results}
    if args.report:
        _write_report(args.report, args, env, results)

    if args.update_baseline:
        if any(values.get("error_count") for values in metrics.values()):
            print("\nbaseline NOT written: some cases errored", file=sys.stderr)
            return 1
        path = gates.save_baseline(args.profile, args.store, metrics)
        print(f"\nbaseline written to {path}")
        return 0

    failures = gates.check(
        metrics,
        gates.load_thresholds(args.profile),
        gates.load_baseline(args.profile, args.store),
    )
    if not failures:
        print("\nGATES PASSED")
        return 0
    print("\nGATES FAILED")
    for failure in failures:
        print(f"  - {failure}")
    return 0 if args.no_gate else 1


def _write_report(
    path: Path, args: argparse.Namespace, env: Environment, results: list[SuiteResult]
) -> None:
    report: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(),
        "profile": args.profile,
        "store": args.store,
        "model": env.container.settings.llm_model,
        "corpus_files": len(env.corpus.results),
        "suites": {
            s.name: {
                "metrics": s.metrics,
                "cases": [{"id": c.id, "passed": c.passed, **c.notes} for c in s.cases],
            }
            for s in results
        },
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
    print(f"\nreport written to {path}")


def _cmd_sweep(args: argparse.Namespace) -> int:
    env = build_environment(args.profile, args.store, min_relevance=0.0)
    thresholds = [round(0.05 * i, 2) for i in range(0, 15)]
    rows = sweep_thresholds(env, load_answers(), thresholds)
    print(f"{'threshold':>10} {'answerable recall':>18} {'abstention':>11} {'balanced':>9}")
    for row in rows:
        print(
            f"{row.threshold:>10.2f} {row.answerable_recall:>18.3f} "
            f"{row.abstention_rate:>11.3f} {row.balanced_accuracy:>9.3f}"
        )
    best = max(rows, key=lambda r: (r.balanced_accuracy, -r.threshold))
    print(f"\nbest balanced accuracy at {best.threshold:.2f}; current setting is in .env / config")
    return 0


def _cmd_validate(_: argparse.Namespace) -> int:
    """Dataset integrity: sources exist and every expected fact is really in a cited source."""
    from support_evals.runner import CORPUS_DIR

    registry = LoaderRegistry(default_loaders())
    text_by_source: dict[str, str] = {}
    for path in sorted(p for p in CORPUS_DIR.rglob("*") if p.is_file()):
        parsed = registry.for_filename(path.name).load(path.read_bytes(), path.name)
        text_by_source[path.relative_to(CORPUS_DIR).as_posix()] = "\n".join(
            [
                parsed.title,
                *(
                    " ".join(section.heading_path) + " " + section.text
                    for section in parsed.sections
                ),
            ]
        )
    retrieval, answers = load_retrieval(), load_answers()
    problems: list[str] = []
    all_cases: list[RetrievalCase | AnswerCase] = [*retrieval, *answers]
    for case in all_cases:
        problems += [
            f"{case.id}: unknown source {s}"
            for s in case.expected_sources
            if s not in text_by_source
        ]
    for case in answers:
        haystack = " ".join(text_by_source.get(s, "") for s in case.expected_sources).lower()
        for alternatives in case.expected_facts:
            if not any(a.lower() in haystack for a in alternatives):
                problems.append(
                    f"{case.id}: fact {list(alternatives)} not in {case.expected_sources}"
                )
    for problem in problems:
        print(problem, file=sys.stderr)
    print(f"{len(retrieval)} retrieval and {len(answers)} answer cases checked")
    return 1 if problems else 0


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    handlers = {"run": _cmd_run, "sweep": _cmd_sweep, "validate": _cmd_validate}
    try:
        return handlers[args.command](args)
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
