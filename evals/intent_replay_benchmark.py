"""Bounded, offline, counterbalanced runs of the fixed intent replay fixtures.

Run: python -m evals.intent_replay_benchmark --rounds 3
No provider mode, dynamic input, external corpus or production changes.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
from collections.abc import Iterable
from statistics import median
from typing import Any

from evals import intent_budget_demo as demo

_ROUNDS = (3, 6)
_SETTINGS = ("route", "budget_ms", "budget_scope", "publish_delay_ms", "simulated_ms")
_OUTCOMES = (
    "outcome",
    "result",
    "degraded",
    "rewrite",
    "searches",
    "supplemental_searches",
    "generated",
    "external_model_calls",
    "model_outcome",
    "retry_outcome",
    "input_tokens",
    "output_tokens",
)
_TIMES = ("first_ms", "done_ms", "retry_elapsed_ms", "model_elapsed_ms", "search_elapsed_ms")


def _distribution(values: Iterable[int | None]) -> dict[str, int | float | None]:
    observations = list(values)
    available = [value for value in observations if value is not None]
    return {
        "n": len(available),
        "missing": len(observations) - len(available),
        "min": min(available, default=None),
        "median": median(available) if available else None,
        "max": max(available, default=None),
    }


async def _run(case: str, variant: str) -> dict[str, Any]:
    # replay constructs a fresh model, retriever, circuit breaker and executor for every run.
    row = await demo.replay(case, variant)
    if (
        row["schema_version"] != 2
        or row["mode"] != "synthetic_offline"
        or (row["case"], row["variant"]) != (case, variant)
        or row["external_model_calls"] != 0
        or row["searches"] != len(row["search_elapsed_ms"])
        or row["searches"] != 1 + row["supplemental_searches"]
    ):
        raise ValueError("inconsistent offline fixture")
    return row


def _summarize(group: dict[str, Any]) -> None:
    samples = group["samples"]
    group["repeats_agree"] = len(group["outcomes"]) == 1
    # The primary completes before any rewrite. Supplemental calls may overlap;
    # report them individually, never add their durations to the end-to-end time.
    group["observed_ms"] = {
        "first": _distribution(s["first_ms"] for s in samples),
        "done": _distribution(s["done_ms"] for s in samples),
        "model": _distribution(s["model_elapsed_ms"] for s in samples),
        "retry": _distribution(s["retry_elapsed_ms"] for s in samples),
        "primary_search": _distribution(s["search_elapsed_ms"][0] for s in samples),
        "supplemental_search_per_call": _distribution(
            elapsed for s in samples for elapsed in s["search_elapsed_ms"][1:]
        ),
    }


async def benchmark(*, rounds: int = 3) -> dict[str, Any]:
    """Prewarm each path once, then rotate variant positions within every fixture."""
    if type(rounds) is not int or rounds not in _ROUNDS or rounds % len(demo.VARIANTS):
        raise ValueError("use three or six balanced rounds")

    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for case in demo.CASES:
        for variant in demo.VARIANTS:
            warmup = await _run(case, variant)
            groups[case, variant] = {
                "case": case,
                "variant": variant,
                "configured": {name: warmup[name] for name in _SETTINGS},
                "outcomes": [],
                "samples": [],
            }

    order = 0
    for step in range(rounds):
        for offset in range(len(demo.CASES)):
            index = (step + offset) % len(demo.CASES)
            case = demo.CASES[index]
            start = (index + step) % len(demo.VARIANTS)
            variants = demo.VARIANTS[start:] + demo.VARIANTS[:start]
            for position, variant in enumerate(variants, start=1):
                row = await _run(case, variant)
                group = groups[case, variant]
                if any(group["configured"][name] != row[name] for name in _SETTINGS):
                    raise ValueError("fixture configuration changed during the run")
                # Preserve disagreements without retaining question text or generated prose.
                outcome = {name: row[name] for name in _OUTCOMES}
                outcome["answer_sha256"] = hashlib.sha256(row["answer"].encode()).hexdigest()
                if outcome not in group["outcomes"]:
                    group["outcomes"].append(outcome)
                order += 1
                group["samples"].append(
                    {
                        "order": order,
                        "round": step + 1,
                        "position": position,
                        "outcome_index": group["outcomes"].index(outcome),
                        **{name: row[name] for name in _TIMES},
                    }
                )

    for group in groups.values():
        _summarize(group)
    return {
        "schema_version": 1,
        "mode": "synthetic_offline_repeated",
        "timing_scope": "local pipeline including simulated waits",
        "warmup_count": len(groups),
        "rounds": rounds,
        "sample_count": order,
        "repeats_agree": all(g["repeats_agree"] for g in groups.values()),
        "groups": list(groups.values()),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, choices=_ROUNDS, default=3)
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    print(json.dumps(asyncio.run(benchmark(rounds=args.rounds)), ensure_ascii=False, indent=2))
