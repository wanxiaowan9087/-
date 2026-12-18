"""Fast deterministic fixtures for repeat scheduling and timing aggregation."""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

import pytest
from evals import intent_budget_demo as demo
from evals.intent_replay_benchmark import benchmark


def _fixture(case: str, variant: str, elapsed: int = 10) -> dict[str, Any]:
    return {
        "mode": "synthetic_offline",
        "schema_version": 2,
        "case": case,
        "variant": variant,
        "route": "legacy" if variant == "current" else "joint",
        "budget_ms": 650 if variant == "joint" else 1500,
        "budget_scope": "model_only" if variant == "current" else "model_and_search",
        "publish_delay_ms": 0,
        "simulated_ms": {"per_model_call": 200, "per_search": 40},
        "first_ms": elapsed,
        "done_ms": elapsed + 3,
        "model_elapsed_ms": None,
        "retry_elapsed_ms": None,
        "search_elapsed_ms": [elapsed],
        "outcome": "completed",
        "answer": "sample-reply-do-not-emit",
        "generated": 1,
        "result": "retrieved",
        "degraded": (),
        "rewrite": 0,
        "searches": 1,
        "supplemental_searches": 0,
        "external_model_calls": 0,
        "input_tokens": None,
        "output_tokens": None,
        "model_outcome": "not_called",
        "retry_outcome": "skipped",
    }


@pytest.mark.parametrize("rounds", [3, 6])
async def test_every_path_warms_once_and_runs_in_each_position_equally(
    monkeypatch: pytest.MonkeyPatch, rounds: int
) -> None:
    calls: Counter[tuple[str, str]] = Counter()
    order = []

    async def replay(case: str, variant: str) -> dict[str, Any]:
        key = case, variant
        calls[key] += 1
        order.append(key)
        if calls[key] == 1:
            return dict(_fixture(case, variant, 9999), generated=99, answer="cold")
        return _fixture(case, variant, calls[key] - 1)

    monkeypatch.setattr(demo, "replay", replay)
    report = await benchmark(rounds=rounds)
    paths = {(case, variant) for case in demo.CASES for variant in demo.VARIANTS}
    assert set(order[:21]) == paths
    assert calls == Counter({key: rounds + 1 for key in paths})
    assert report["warmup_count"] == 21
    assert report["sample_count"] == 21 * rounds
    assert report["repeats_agree"] and len(report["groups"]) == 21
    assert "sample-reply-do-not-emit" not in json.dumps(report)
    assert "9999" not in [str(s["done_ms"]) for g in report["groups"] for s in g["samples"]]
    indices = []
    for group in report["groups"]:
        assert group["repeats_agree"]
        assert group["configured"]["simulated_ms"]["per_search"] == 40
        assert len(group["outcomes"]) == 1 and group["outcomes"][0]["generated"] == 1
        assert group["observed_ms"]["first"] == {
            "n": rounds,
            "missing": 0,
            "min": 1,
            "median": (rounds + 1) / 2,
            "max": rounds,
        }
        assert group["observed_ms"]["model"] == {
            "n": 0,
            "missing": rounds,
            "min": None,
            "median": None,
            "max": None,
        }
        assert Counter(s["position"] for s in group["samples"]) == {
            i: rounds // 3 for i in (1, 2, 3)
        }
        for sample in group["samples"]:
            indices.append(sample["order"])
            assert order[21 + sample["order"] - 1] == (group["case"], group["variant"])
            assert 1 <= sample["round"] <= rounds
    assert sorted(indices) == list(range(1, 21 * rounds + 1))


async def test_missing_first_delta_and_zero_duration_remain_distinct(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: Counter[tuple[str, str]] = Counter()

    async def replay(case: str, variant: str) -> dict[str, Any]:
        calls[case, variant] += 1
        return dict(
            _fixture(case, variant),
            first_ms=[1, None, 0, 6][calls[case, variant] - 1],
            search_elapsed_ms=[5, 8, 9],
            searches=3,
            supplemental_searches=2,
        )

    monkeypatch.setattr(demo, "replay", replay)
    report = await benchmark()
    observed = report["groups"][0]["observed_ms"]
    assert observed["first"] == {"n": 2, "missing": 1, "min": 0, "median": 3, "max": 6}
    assert observed["primary_search"]["n"] == 3
    assert observed["supplemental_search_per_call"] == {
        "n": 6,
        "missing": 0,
        "min": 8,
        "median": 8.5,
        "max": 9,
    }
    assert report["repeats_agree"]


@pytest.mark.parametrize(
    ("field", "changed"), [("generated", 0), ("answer", "changed"), ("retry_outcome", "timeout")]
)
async def test_counter_or_answer_drift_is_retained_not_hidden_in_an_average(
    monkeypatch: pytest.MonkeyPatch, field: str, changed: object
) -> None:
    calls: Counter[tuple[str, str]] = Counter()

    async def replay(case: str, variant: str) -> dict[str, Any]:
        calls[case, variant] += 1
        row = _fixture(case, variant)
        if case == "weak" and variant == "joint" and calls[case, variant] == 3:
            row[field] = changed
        return row

    monkeypatch.setattr(demo, "replay", replay)
    report = await benchmark()
    assert not report["repeats_agree"]
    (group,) = [g for g in report["groups"] if not g["repeats_agree"]]
    assert (group["case"], group["variant"]) == ("weak", "joint")
    assert [s["outcome_index"] for s in group["samples"]] == [0, 1, 0]
    assert len(group["outcomes"]) == 2


@pytest.mark.parametrize("rounds", [0, 1, 4, 9, -3, True, 3.0])
async def test_invalid_or_unbalanced_schedule_rejected_before_any_work(
    monkeypatch: pytest.MonkeyPatch, rounds: Any
) -> None:
    async def unexpected(*args: Any) -> None:
        pytest.fail("invalid schedule must not issue calls")

    monkeypatch.setattr(demo, "replay", unexpected)
    with pytest.raises(ValueError):
        await benchmark(rounds=rounds)


@pytest.mark.parametrize(
    ("field", "value"),
    [("external_model_calls", 1), ("mode", "live"), ("variant", "unknown"), ("searches", 2)],
)
async def test_non_fixture_results_cannot_enter_the_offline_sample(
    monkeypatch: pytest.MonkeyPatch, field: str, value: Any
) -> None:
    async def replay(case: str, variant: str) -> dict[str, Any]:
        return {**_fixture(case, variant), field: value}

    monkeypatch.setattr(demo, "replay", replay)
    with pytest.raises(ValueError):
        await benchmark()
