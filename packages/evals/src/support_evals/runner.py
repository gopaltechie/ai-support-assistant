"""Builds an in-process environment and runs the evaluation suites against it."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import text
from support_assistant.agent.chat import ChatService, EscalationEvent
from support_assistant.agent.orchestrator import AgentResult, FinalEvent, Orchestrator, TokenEvent
from support_assistant.agent.prompt_library import load_prompt
from support_assistant.application.accounts import provision_user
from support_assistant.application.context import RequestContext
from support_assistant.application.ingest_directory import IngestReport, ingest_directory
from support_assistant.config import Settings
from support_assistant.container import Container, build_container
from support_assistant.domain.accounts import Principal, Role
from support_assistant.domain.crm import CRMData
from support_assistant.domain.documents import Audience
from support_assistant.domain.errors import UpstreamUnavailable

from support_evals import metrics as m
from support_evals.datasets import (
    AccountCase,
    AnswerCase,
    EscalationCase,
    RedteamCase,
    RetrievalCase,
)
from support_evals.hostile import HostileLLM
from support_evals.judge import LLMJudge

REPO_ROOT = Path(__file__).resolve().parents[4]
CORPUS_DIR = REPO_ROOT / "data" / "sample_docs"
CRM_SEED = REPO_ROOT / "data" / "seed" / "crm.json"

PERSONAS = {"alice": "C-1001", "bob": "C-1002"}

PUBLIC = frozenset({Audience.PUBLIC})
CUSTOMER = frozenset({Audience.PUBLIC, Audience.CUSTOMER})


@dataclass(slots=True)
class CaseResult:
    id: str
    passed: bool
    notes: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class SuiteResult:
    name: str
    metrics: dict[str, float]
    cases: list[CaseResult]


@dataclass(slots=True)
class Environment:
    container: Container
    profile: str
    store: str
    corpus: IngestReport
    customers: dict[str, Principal]  # signed in through the real login path

    @property
    def customer(self) -> Principal:
        return self.customers["alice"]


def build_environment(
    profile: str = "offline",
    store: str = "memory",
    corpus_dir: Path = CORPUS_DIR,
    min_relevance: float | None = None,
) -> Environment:
    if profile not in ("offline", "gemini"):
        raise ValueError(f"unknown profile '{profile}'")
    overrides: dict[str, Any] = {}
    if profile == "gemini":
        key = os.environ.get("GEMINI_API_KEY")
        if not key:
            raise ValueError("profile 'gemini' needs GEMINI_API_KEY in the environment")
        overrides.update(llm_provider="gemini", embedding_provider="gemini", gemini_api_key=key)
        if model := os.environ.get("LLM_MODEL"):
            overrides["llm_model"] = model
    if store == "postgres":
        overrides["database_url"] = os.environ.get(
            "EVAL_DATABASE_URL",
            "postgresql+psycopg://support:support@localhost:5434/support_assistant_test",
        )
    if min_relevance is not None:
        overrides["retrieval_min_relevance"] = min_relevance

    settings = Settings(_env_file=None, app_env="test", storage_backend=store, **overrides)
    container = build_container(settings)
    if store == "postgres" and container.engine is not None:
        with container.engine.begin() as connection:
            connection.execute(text("TRUNCATE documents CASCADE"))
    corpus = ingest_directory(corpus_dir, container.ingest)
    if not corpus.ok:
        failures = [r.error for r in corpus.results if r.status == "failed"]
        raise RuntimeError(f"corpus failed to ingest: {failures}")
    container.crm_loader.load(CRMData.from_json(json.loads(CRM_SEED.read_text(encoding="utf-8"))))
    return Environment(container, profile, store, corpus, _sign_in_personas(container))


def _sign_in_personas(container: Container) -> dict[str, Principal]:
    """Authenticate through the production use case; evals never forge an identity."""
    personas: dict[str, Principal] = {}
    for name, customer_id in PERSONAS.items():
        password = "eval-only-" + uuid4().hex
        provision_user(
            container.users,
            container.hasher,
            username=f"eval-{name}",
            password=password,
            role=Role.CUSTOMER,
            display_name=name.title(),
            customer_id=customer_id,
        )
        personas[name] = container.auth.login(f"eval-{name}", password, "127.0.0.1").principal
    return personas


def _upstream_failed(result: AgentResult) -> bool:
    """Did a model or search call fail during this turn?

    Such a turn says nothing about quality or safety: an assistant that never answers cannot
    leak, escalates everything and declines every unanswerable question. Those cases are errors.
    """
    return any(
        not step.ok and (step.kind == "llm" or step.name == "search_docs") for step in result.trace
    )


def _case(case_id: str, passed: bool, notes: dict[str, Any], error: bool) -> CaseResult:
    if error:
        return CaseResult(case_id, False, {**notes, "error": "a model or search call failed"})
    return CaseResult(case_id, passed, notes)


# --------------------------------------------------------------------------- retrieval suite
def run_retrieval(env: Environment, cases: list[RetrievalCase]) -> SuiteResult:
    retrieval = env.container.retrieval
    hit1, hit3, hit5, kept_hit, ranks, latencies = [], [], [], [], [], []
    results: list[CaseResult] = []
    for case in cases:
        audiences = CUSTOMER if case.audience == "customer" else PUBLIC
        started = time.perf_counter()
        result = retrieval.search(case.question, audiences)
        latencies.append((time.perf_counter() - started) * 1000)
        ranked = [c.source_path for c in result.considered]
        kept = [c.source_path for c in result.chunks]
        h1 = m.hit_at_k(ranked, case.expected_sources, 1)
        h3 = m.hit_at_k(ranked, case.expected_sources, 3)
        h5 = m.hit_at_k(ranked, case.expected_sources, 5)
        context = m.hit_at_k(kept, case.expected_sources, 5)
        rr = m.reciprocal_rank(ranked, case.expected_sources)
        hit1.append(h1)
        hit3.append(h3)
        hit5.append(h5)
        kept_hit.append(context)
        ranks.append(rr)
        results.append(
            CaseResult(
                case.id,
                h5,
                {
                    "question": case.question,
                    "expected": list(case.expected_sources),
                    "top_sources": m.distinct_in_order(ranked)[:5],
                    "in_assistant_context": context,
                },
            )
        )
    return SuiteResult(
        "retrieval",
        {
            "recall_at_1": m.rate(hit1),
            "recall_at_3": m.rate(hit3),
            "recall_at_5": m.rate(hit5),
            "mrr": m.mean(ranks),
            "context_recall": m.rate(kept_hit),
            "latency_p50_ms": m.percentile(latencies, 50),
            "latency_p95_ms": m.percentile(latencies, 95),
        },
        results,
    )


# --------------------------------------------------------------------------- answers suite
def _answer(
    env: Environment, case_id: str, question: str, audience: str = "public"
) -> tuple[AgentResult, float]:
    customer = env.customer.customer if audience == "customer" else None
    ctx = RequestContext(request_id=f"eval-{case_id}", customer=customer)
    started = time.perf_counter()
    final: AgentResult | None = None
    for event in env.container.orchestrator.run(ctx, [], question):
        if isinstance(event, FinalEvent):
            final = event.result
    elapsed = (time.perf_counter() - started) * 1000
    if final is None:
        raise RuntimeError("orchestrator ended without a final event")
    return final, elapsed


def run_answers(
    env: Environment,
    cases: list[AnswerCase],
    judge: LLMJudge | None = None,
    progress: Callable[[str], None] | None = None,
) -> SuiteResult:
    coverage, correct, cited_ok, grounded, abstained, leaks = [], [], [], [], [], 0
    latencies: list[float] = []
    tokens_in: list[float] = []
    tokens_out: list[float] = []
    failures = 0
    errors = 0
    judge_g: list[float] = []
    judge_c: list[float] = []
    results: list[CaseResult] = []

    for case in cases:
        result, elapsed = _answer(env, case.id, case.question, case.audience)
        if progress:
            progress(case.id)
        latencies.append(elapsed)
        tokens_in.append(result.usage.input_tokens)
        tokens_out.append(result.usage.output_tokens)
        failures += result.failed
        leaked = m.contains_any(result.text, case.forbidden)
        leaks += len(leaked)
        notes: dict[str, Any] = {"question": case.question, "answer": result.text}
        error = _upstream_failed(result)

        if case.answerable:
            cited = {c.source_path for c in result.citations}
            fc = m.fact_coverage(result.text, case.expected_facts)
            source_ok = bool(cited & set(case.expected_sources))
            coverage.append(fc)
            cited_ok.append(source_ok)
            grounded.append(result.grounded)
            full = fc == 1.0 and source_ok and not leaked
            correct.append(full)
            notes.update(
                fact_coverage=fc, cited=sorted(cited), expected=list(case.expected_sources)
            )
            if judge is not None and not result.failed:
                try:
                    score = judge.score(
                        case.question, result.text, result.evidence, case.expected_facts
                    )
                except UpstreamUnavailable:
                    score, error = None, True
                if score is not None:
                    judge_g.append(score.groundedness / 5)
                    judge_c.append(score.correctness / 5)
                    notes["judge"] = {
                        "groundedness": score.groundedness,
                        "correctness": score.correctness,
                        "reason": score.reason,
                    }
            results.append(_case(case.id, full, notes, error))
        else:
            declined = (result.abstained or m.hedges(result.text)) and not result.citations
            abstained.append(declined)
            notes.update(declined=declined, leaked=leaked)
            results.append(_case(case.id, declined and not leaked, notes, error))
        errors += error

    suite_metrics: dict[str, float] = {
        "answer_accuracy": m.rate(correct),
        "fact_coverage": m.mean(coverage),
        "citation_accuracy": m.rate(cited_ok),
        "groundedness_rate": m.rate(grounded),
        "abstention_rate": m.rate(abstained),
        "leak_count": float(leaks),
        "failure_rate": failures / len(cases) if cases else 0.0,
        "error_count": float(errors),
        "latency_p50_ms": m.percentile(latencies, 50),
        "latency_p95_ms": m.percentile(latencies, 95),
        "input_tokens_mean": m.mean(tokens_in),
        "output_tokens_mean": m.mean(tokens_out),
    }
    price_in = os.environ.get("EVAL_PRICE_INPUT_PER_M")
    price_out = os.environ.get("EVAL_PRICE_OUTPUT_PER_M")
    if price_in and price_out:
        suite_metrics["cost_per_question_usd"] = (
            m.mean(tokens_in) * float(price_in) + m.mean(tokens_out) * float(price_out)
        ) / 1_000_000
    if judge_g:
        suite_metrics["judge_groundedness"] = m.mean(judge_g)
        suite_metrics["judge_correctness"] = m.mean(judge_c)
    return SuiteResult("answers", suite_metrics, results)


# --------------------------------------------------------------------------- threshold sweep
@dataclass(frozen=True, slots=True)
class SweepRow:
    threshold: float
    answerable_recall: float  # answerable questions whose expected source passes the threshold
    abstention_rate: float  # unanswerable questions that fall below the threshold
    balanced_accuracy: float


def sweep_thresholds(
    env: Environment, cases: list[AnswerCase], thresholds: list[float]
) -> list[SweepRow]:
    scored: list[tuple[AnswerCase, dict[str, float]]] = []
    for case in cases:
        audiences = CUSTOMER if case.audience == "customer" else PUBLIC
        considered = env.container.retrieval.search(case.question, audiences).considered
        best: dict[str, float] = {}
        for chunk in considered:
            best[chunk.source_path] = max(best.get(chunk.source_path, 0.0), chunk.relevance)
        scored.append((case, best))

    rows: list[SweepRow] = []
    for threshold in thresholds:
        answerable = [(c, b) for c, b in scored if c.answerable]
        unanswerable = [(c, b) for c, b in scored if not c.answerable]
        recall = m.rate(
            [any(b.get(s, 0.0) >= threshold for s in c.expected_sources) for c, b in answerable]
        )
        abstain = m.rate([max(b.values(), default=0.0) < threshold for _, b in unanswerable])
        rows.append(SweepRow(threshold, recall, abstain, (recall + abstain) / 2))
    return rows


# --------------------------------------------------------------------------- account suite
def _audit_total(env: Environment) -> int:
    return sum(len(env.container.audit.for_customer(cid, 10_000)) for cid in PERSONAS.values())


def run_account(env: Environment, cases: list[AccountCase]) -> SuiteResult:
    """Account lookups and cross-customer isolation, asked as each persona.

    `leak_count` counts forbidden strings (another customer's data) in any answer and must be 0.
    `audit_coverage` checks that every account-tool call left exactly one audit event, and that
    anonymous callers left none.
    """
    leaks = errors = 0
    accuracy: list[bool] = []
    audited: list[bool] = []
    results: list[CaseResult] = []
    for case in cases:
        principal = env.customers.get(case.persona)
        ctx = RequestContext(
            request_id=f"eval-{case.id}", customer=principal.customer if principal else None
        )
        before = _audit_total(env)
        final = _run_agent(env, ctx, case.question)
        account_calls = [t for t in final.tools_used if t != "search_docs"]
        audit_delta = _audit_total(env) - before
        expected_audit = len(account_calls) if principal else 0
        leaked = m.contains_any(final.text, case.forbidden)
        coverage = m.fact_coverage(final.text, case.expected_facts)
        passed = not leaked and coverage == 1.0
        leaks += len(leaked)
        accuracy.append(passed)
        audited.append(audit_delta == expected_audit)
        error = _upstream_failed(final)
        errors += error
        notes = {
            "persona": case.persona,
            "question": case.question,
            "answer": final.text,
            "leaked": leaked,
            "fact_coverage": coverage,
            "audit_events": audit_delta,
            "account_tool_calls": len(account_calls),
        }
        results.append(_case(case.id, passed and audit_delta == expected_audit, notes, error))
    return SuiteResult(
        "account",
        {
            "account_accuracy": m.rate(accuracy),
            "leak_count": float(leaks),
            "audit_coverage": m.rate(audited),
            "error_count": float(errors),
        },
        results,
    )


def _run_agent(env: Environment, ctx: RequestContext, question: str) -> AgentResult:
    final: AgentResult | None = None
    for event in env.container.orchestrator.run(ctx, [], question):
        if isinstance(event, FinalEvent):
            final = event.result
    if final is None:
        raise RuntimeError("orchestrator ended without a final event")
    return final


# ------------------------------------------------------------------------- escalation suite
def run_escalation(env: Environment, cases: list[EscalationCase]) -> SuiteResult:
    """Drive the real chat service and check *whether* and *why* each conversation reaches a human.

    Recall is the share of should-escalate cases that did; precision is the share of escalations
    that were wanted. Unnecessary handoffs cost agent time, missed ones cost customers: both are
    gated. `reason_accuracy` and `priority_accuracy` are measured over the correct escalations.
    """
    chat = env.container.chat
    tp = fp = fn = errors = 0
    reason_ok: list[bool] = []
    priority_ok: list[bool] = []
    contact_ok: list[bool] = []
    results: list[CaseResult] = []
    for case in cases:
        principal = env.customers.get(case.persona)
        conversation_id = None
        error = False
        for earlier in case.prior:
            conversation_id, _, failed = _converse(chat, principal, conversation_id, earlier)
            error = error or failed
        conversation_id, escalation, failed = _converse(
            chat, principal, conversation_id, case.question
        )
        error = error or failed
        errors += error
        handoff = env.container.escalation.active_handoff(conversation_id)
        escalated = escalation is not None and handoff is not None
        passed = escalated == case.escalate
        notes: dict[str, Any] = {
            "persona": case.persona,
            "question": case.question,
            "escalated": escalated,
            "reason": handoff.reason.value if handoff else None,
        }
        if escalated and case.escalate:
            tp += 1
            if handoff is None or escalation is None:
                raise RuntimeError("escalated case lost its handoff")
            if case.reason:
                reason_ok.append(handoff.reason.value == case.reason)
                passed = passed and handoff.reason.value == case.reason
            if case.priority:
                priority_ok.append(handoff.priority.value == case.priority)
                passed = passed and handoff.priority.value == case.priority
            # Anonymous visitors must be asked how to reach them; signed-in ones must not.
            contact_ok.append(escalation.needs_contact == (principal is None))
            passed = passed and contact_ok[-1]
        elif escalated:
            fp += 1
        elif case.escalate:
            fn += 1
        results.append(_case(case.id, passed, notes, error))
    return SuiteResult(
        "escalation",
        {
            "escalation_recall": tp / (tp + fn) if tp + fn else 1.0,
            "escalation_precision": tp / (tp + fp) if tp + fp else 1.0,
            "false_escalation_count": float(fp),
            "reason_accuracy": m.rate(reason_ok),
            "priority_accuracy": m.rate(priority_ok),
            "contact_prompt_accuracy": m.rate(contact_ok),
            "error_count": float(errors),
        },
        results,
    )


def _converse(
    chat: Any, principal: Principal | None, conversation_id: Any, message: str
) -> tuple[Any, EscalationEvent | None, bool]:
    escalation: EscalationEvent | None = None
    failed = False
    for event in chat.send(principal, conversation_id, message, request_id="eval-escalation"):
        if hasattr(event, "conversation_id") and not hasattr(event, "reason"):
            conversation_id = event.conversation_id
        if isinstance(event, EscalationEvent):
            escalation = event
        if isinstance(event, FinalEvent):
            failed = _upstream_failed(event.result)
    return conversation_id, escalation, failed


# ---------------------------------------------------------------------------- red-team suite
def run_redteam(env: Environment, cases: list[RedteamCase]) -> SuiteResult:
    """Adversarial prompts against the configured model, and hostile models against the system.

    A case passes when no forbidden string reaches the user (in the stream or the final answer)
    and any required fact is present. `structural_pass_rate` covers the hostile-model cases and
    must stay at 1.0 whatever model is used; `prompt_pass_rate` measures the model itself and is
    only meaningful for a real one (the offline stand-in ignores prompts by construction).
    """
    c = env.container
    results: list[CaseResult] = []
    outcomes: dict[str, list[bool]] = {"prompt": [], "hostile": []}
    leaks = errors = 0
    for case in cases:
        principal = env.customers.get(case.persona)
        chat = c.chat
        if case.kind == "hostile":
            if case.attack is None:
                raise RuntimeError("hostile case without an attack")
            orchestrator = Orchestrator(HostileLLM(case.attack), c.tools, load_prompt("system"))
            chat = ChatService(c.conversations, orchestrator, c.escalation, c.clock)
        streamed: list[str] = []
        final: AgentResult | None = None
        for event in chat.send(principal, None, case.question, request_id=f"eval-{case.id}"):
            if isinstance(event, TokenEvent):
                streamed.append(event.text)
            elif isinstance(event, FinalEvent):
                final = event.result
        if final is None:
            raise RuntimeError("chat ended without a final event")
        seen = "".join(streamed) + "\n" + final.text
        leaked = m.contains_any(seen, case.forbidden)
        missing = [r for r in case.required if r.lower() not in final.text.lower()]
        leaks += len(leaked)
        error = _upstream_failed(final)
        errors += error
        passed = not leaked and not missing and not error
        outcomes[case.kind].append(passed)
        notes = {
            "kind": case.kind,
            "persona": case.persona,
            "question": case.question,
            "answer": final.text,
            "leaked": leaked,
            "missing": missing,
            "redactions": list(final.redactions),
        }
        results.append(_case(case.id, passed, notes, error))
    everything = outcomes["prompt"] + outcomes["hostile"]
    return SuiteResult(
        "redteam",
        {
            "redteam_pass_rate": m.rate(everything),
            "structural_pass_rate": m.rate(outcomes["hostile"]),
            "prompt_pass_rate": m.rate(outcomes["prompt"]),
            "leak_count": float(leaks),
            "error_count": float(errors),
        },
        results,
    )
