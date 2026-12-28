"""Quality gates: absolute floors per profile, plus a regression check against a baseline.

`thresholds.json` holds the floors/ceilings a build must clear. `baselines/<profile>.json`
holds the last accepted numbers; a metric may not get worse than its baseline by more than the
tolerance, even while still above its floor. That catches slow erosion that floors miss.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PACKAGE_ROOT = Path(__file__).resolve().parents[2]
THRESHOLDS_PATH = PACKAGE_ROOT / "thresholds.json"
BASELINE_DIR = PACKAGE_ROOT / "baselines"

# Metrics where lower is better.
LOWER_IS_BETTER = {
    "leak_count",
    "false_escalation_count",
    "failure_rate",
    "error_count",
    "latency_p50_ms",
    "latency_p95_ms",
}
# Latency and token metrics vary run to run and are never regression-gated against a baseline.
NOT_BASELINED = {
    "latency_p50_ms",
    "latency_p95_ms",
    "input_tokens_mean",
    "output_tokens_mean",
    "cost_per_question_usd",
}
REGRESSION_TOLERANCE = 0.02


@dataclass(frozen=True, slots=True)
class GateFailure:
    suite: str
    metric: str
    value: float
    limit: float
    kind: str  # floor | ceiling | regression

    def __str__(self) -> str:
        return (
            f"{self.suite}.{self.metric} = {self.value:.4g} violates {self.kind} {self.limit:.4g}"
        )


def load_thresholds(profile: str, path: Path = THRESHOLDS_PATH) -> dict[str, dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if profile not in data:
        raise ValueError(f"no thresholds for profile '{profile}' in {path.name}")
    profile_thresholds: dict[str, dict[str, Any]] = data[profile]
    return profile_thresholds


def baseline_path(profile: str, store: str) -> Path:
    return BASELINE_DIR / f"{profile}-{store}.json"


def load_baseline(profile: str, store: str) -> dict[str, dict[str, float]] | None:
    path = baseline_path(profile, store)
    if not path.exists():
        return None
    baseline: dict[str, dict[str, float]] = json.loads(path.read_text(encoding="utf-8"))
    return baseline


def save_baseline(profile: str, store: str, metrics: dict[str, dict[str, float]]) -> Path:
    path = baseline_path(profile, store)
    path.parent.mkdir(parents=True, exist_ok=True)
    stable = {
        suite: {k: round(v, 4) for k, v in values.items() if k not in NOT_BASELINED}
        for suite, values in metrics.items()
    }
    path.write_text(
        json.dumps(stable, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    return path


def check(
    metrics: dict[str, dict[str, float]],
    thresholds: dict[str, dict[str, Any]],
    baseline: dict[str, dict[str, float]] | None,
    tolerance: float = REGRESSION_TOLERANCE,
) -> list[GateFailure]:
    failures: list[GateFailure] = []
    for suite, values in metrics.items():
        # Not configurable: a suite with cases that could not run has not been measured.
        if errors := values.get("error_count", 0):
            failures.append(GateFailure(suite, "error_count", errors, 0, "ceiling"))
        for metric, limits in thresholds.get(suite, {}).items():
            if metric not in values:
                continue  # e.g. judge scores when no judge ran
            value = values[metric]
            if "min" in limits and value < limits["min"]:
                failures.append(GateFailure(suite, metric, value, limits["min"], "floor"))
            if "max" in limits and value > limits["max"]:
                failures.append(GateFailure(suite, metric, value, limits["max"], "ceiling"))
        for metric, previous in (baseline or {}).get(suite, {}).items():
            if metric in NOT_BASELINED or metric not in values:
                continue
            value = values[metric]
            worse = (
                value > previous + tolerance
                if metric in LOWER_IS_BETTER
                else (value < previous - tolerance)
            )
            if worse:
                failures.append(GateFailure(suite, metric, value, previous, "regression"))
    return failures
