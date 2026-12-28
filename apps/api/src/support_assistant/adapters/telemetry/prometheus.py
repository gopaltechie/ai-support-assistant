"""Prometheus metrics. Labels are bounded sets (route templates, enums), never user input."""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest

CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
_HTTP_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30)
_TURN_BUCKETS = (0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 40, 80)


class PrometheusTelemetry:
    def __init__(self, registry: CollectorRegistry | None = None) -> None:
        self.registry = registry or CollectorRegistry()
        r = self.registry
        self._http = Counter(
            "http_requests_total", "HTTP requests", ["method", "route", "status"], registry=r
        )
        self._http_seconds = Histogram(
            "http_request_duration_seconds",
            "HTTP request latency",
            ["method", "route"],
            buckets=_HTTP_BUCKETS,
            registry=r,
        )
        self._turns = Counter("chat_turns_total", "Chat turns by outcome", ["outcome"], registry=r)
        self._turn_seconds = Histogram(
            "chat_turn_duration_seconds", "Chat turn latency", buckets=_TURN_BUCKETS, registry=r
        )
        self._tokens = Counter("llm_tokens_total", "LLM tokens", ["direction"], registry=r)
        self._tools = Counter("agent_tool_calls_total", "Tool calls", ["tool", "ok"], registry=r)
        self._guardrails = Counter(
            "guardrail_events_total", "Guardrail activations", ["kind"], registry=r
        )
        self._escalations = Counter("escalations_total", "Handoffs created", ["reason"], registry=r)

    # --- Telemetry port
    def turn(self, outcome: str, seconds: float, input_tokens: int, output_tokens: int) -> None:
        self._turns.labels(outcome).inc()
        self._turn_seconds.observe(seconds)
        self._tokens.labels("input").inc(input_tokens)
        self._tokens.labels("output").inc(output_tokens)

    def tool(self, name: str, ok: bool) -> None:
        self._tools.labels(name, "true" if ok else "false").inc()

    def guardrail(self, kind: str) -> None:
        self._guardrails.labels(kind).inc()

    def escalation(self, reason: str) -> None:
        self._escalations.labels(reason).inc()

    # --- HTTP
    def request(self, method: str, route: str, status: int, seconds: float) -> None:
        self._http.labels(method, route, str(status)).inc()
        self._http_seconds.labels(method, route).observe(seconds)

    def render(self) -> bytes:
        return generate_latest(self.registry)
