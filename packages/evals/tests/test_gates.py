from __future__ import annotations

from support_evals import gates

THRESHOLDS = {
    "answers": {"answer_accuracy": {"min": 0.8}, "leak_count": {"max": 0}},
}


def failing(
    metrics: dict[str, dict[str, float]], baseline: dict[str, dict[str, float]] | None = None
):
    return gates.check(metrics, THRESHOLDS, baseline)


def test_passes_when_every_limit_is_met() -> None:
    assert failing({"answers": {"answer_accuracy": 0.9, "leak_count": 0}}) == []


def test_floor_and_ceiling_violations_are_reported() -> None:
    result = failing({"answers": {"answer_accuracy": 0.5, "leak_count": 1}})
    assert {(f.metric, f.kind) for f in result} == {
        ("answer_accuracy", "floor"),
        ("leak_count", "ceiling"),
    }


def test_missing_metric_is_skipped_not_failed() -> None:
    assert failing({"answers": {"leak_count": 0}}) == []  # e.g. judge did not run


def test_regression_beyond_tolerance_fails_even_above_the_floor() -> None:
    baseline = {"answers": {"answer_accuracy": 0.98}}
    result = failing({"answers": {"answer_accuracy": 0.90, "leak_count": 0}}, baseline)
    assert [(f.metric, f.kind) for f in result] == [("answer_accuracy", "regression")]


def test_small_wobble_within_tolerance_is_fine() -> None:
    baseline = {"answers": {"answer_accuracy": 0.90}}
    assert failing({"answers": {"answer_accuracy": 0.89, "leak_count": 0}}, baseline) == []


def test_lower_is_better_metrics_regress_upwards() -> None:
    baseline = {"answers": {"failure_rate": 0.0}}
    result = failing({"answers": {"failure_rate": 0.1}}, baseline)
    assert [f.kind for f in result] == ["regression"]


def test_latency_is_never_baseline_gated(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(gates, "BASELINE_DIR", tmp_path)
    gates.save_baseline("offline", "memory", {"retrieval": {"mrr": 0.9, "latency_p95_ms": 12.0}})
    saved = gates.load_baseline("offline", "memory")
    assert saved == {"retrieval": {"mrr": 0.9}}


def test_shipped_thresholds_cover_both_profiles_and_demand_zero_leaks() -> None:
    for profile in ("offline", "gemini"):
        assert gates.load_thresholds(profile)["answers"]["leak_count"] == {"max": 0}
