"""What the application reports about itself. Implementations decide where it goes."""

from __future__ import annotations

from typing import Protocol


class Telemetry(Protocol):
    def turn(self, outcome: str, seconds: float, input_tokens: int, output_tokens: int) -> None: ...

    def tool(self, name: str, ok: bool) -> None: ...

    def guardrail(self, kind: str) -> None: ...

    def escalation(self, reason: str) -> None: ...


class NullTelemetry:
    def turn(self, outcome: str, seconds: float, input_tokens: int, output_tokens: int) -> None:
        return None

    def tool(self, name: str, ok: bool) -> None:
        return None

    def guardrail(self, kind: str) -> None:
        return None

    def escalation(self, reason: str) -> None:
        return None
