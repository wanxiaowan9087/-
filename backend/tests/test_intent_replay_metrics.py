"""The isolated replay measures the real release seam, not a synthetic 1 s delay."""

from __future__ import annotations

import json

import pytest
from evals import intent_budget_demo as demo

from backend.app.adapters.llm import platform_executor


async def test_current_uses_real_zero_delay_and_emits_versioned_offline_measurements() -> None:
    assert platform_executor._ANSWER_REVEAL_DELAY_SECONDS == 0
    row = await demo.replay("clear", "current")
    assert row["schema_version"] == 2
    assert row["mode"] == "synthetic_offline"
    assert row["route"] == "legacy" and row["publish_delay_ms"] == 0
    assert row["retry_outcome"] == "skipped" and row["model_outcome"] == "not_called"
    assert row["retry_elapsed_ms"] is row["model_elapsed_ms"] is None
    assert row["rewrite"] == row["supplemental_searches"] == row["external_model_calls"] == 0
    assert row["searches"] == len(row["search_elapsed_ms"]) == 1
    assert row["input_tokens"] is row["output_tokens"] is None
    assert row["first_ms"] is not None and 0 <= row["first_ms"] <= row["done_ms"]
    assert row["outcome"] == "completed" and row["answer"] == demo.ANSWER
    assert json.loads(json.dumps(row))["first_ms"] == row["first_ms"]


async def test_replay_observes_the_executor_delay_without_patching_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(platform_executor, "_ANSWER_REVEAL_DELAY_SECONDS", 0.003)
    row = await demo.replay("offline", "current")
    assert row["publish_delay_ms"] == 3
    assert row["rewrite"] == 0 and row["retry_outcome"] == "skipped"
    assert "vector_store" in row["degraded"]


@pytest.mark.parametrize(
    ("case", "expected", "extra"),
    [
        ("weak", "finished", 1),
        ("abstain", "abstained", 0),
        ("bad", "malformed", 0),
        ("slow", "timeout", 0),
    ],
)
async def test_joint_budget_counts_only_actual_attempts(
    case: str, expected: str, extra: int
) -> None:
    row = await demo.replay(case, "joint")
    assert row["retry_outcome"] == expected
    assert row["route"] == "joint" and row["budget_ms"] == 650
    assert row["budget_scope"] == "model_and_search"
    assert row["publish_delay_ms"] == 0
    assert row["searches"] == 1 + extra
    assert row["supplemental_searches"] == extra
    assert row["rewrite"] == 1 and row["external_model_calls"] == 0
    assert row["input_tokens"] is None and row["output_tokens"] is None
    assert 0 <= row["model_elapsed_ms"] <= row["retry_elapsed_ms"] <= row["done_ms"]
    assert len(row["search_elapsed_ms"]) == row["searches"]
    assert row["simulated_ms"] == {
        "per_model_call": 2000 if case == "slow" else 200, "per_search": 40,
    }
    if case == "slow":
        assert row["model_outcome"] == "cancelled"
    assert ("query_rewrite" in row["degraded"]) == (case in {"bad", "slow"})
    assert row["generated"] == int(case == "weak")


async def test_budget_labels_distinguish_legacy_model_timeout_from_joint_deadline() -> None:
    legacy = await demo.replay("weak", "current")
    joint = await demo.replay("weak", "joint_1500")
    assert legacy["budget_ms"] == joint["budget_ms"] == 1500
    assert legacy["budget_scope"] == "model_only"
    assert joint["budget_scope"] == "model_and_search"
    assert legacy["publish_delay_ms"] == joint["publish_delay_ms"] == 0
    assert legacy["answer"] == joint["answer"] == demo.ANSWER
    assert legacy["supplemental_searches"] > joint["supplemental_searches"] == 1


@pytest.mark.parametrize(("case", "variant"), [("missing", "current"), ("clear", "unknown")])
async def test_replay_never_silently_substitutes_an_unknown_scenario(
    case: str, variant: str
) -> None:
    with pytest.raises(ValueError):
        await demo.replay(case, variant)
