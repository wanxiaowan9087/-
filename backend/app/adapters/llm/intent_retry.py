"""One optional model call and one supplemental search under a shared deadline."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import replace
from time import monotonic
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from backend.app.core.circuit_breaker import CircuitBreaker
from backend.app.core.model_usage import metered_invoke, model_token_counts
from backend.app.rag.models import RetrievalResult
from backend.app.rag.ports import RetrieverPort
from backend.app.rag.retrieval_planning import _requested_models

logger = logging.getLogger(__name__)

PROMPT = (
    '扫地机器人客服。仅输出 JSON 对象，如 {"topics":["care"],"query":"主刷缠毛清理"}。'
    "按提问顺序选1至3个不同主题：care保养、fault故障、power电池、choice选购、"
    'fit适用场景、price价格。无法确定时只输出 {"topics":[]}，不要改写。'
    "确定时合成一条简洁检索词，保留所有型号、"
    "错误码、数字和限制条件，不添加事实，不回答。用户问题：\n"
)
Topic = Literal["care", "fault", "power", "choice", "fit", "price"]


class IntentHint(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    topics: list[Topic] = Field(min_length=1, max_length=3)
    query: str = Field(min_length=1, max_length=100)


class IntentAbstention(BaseModel):
    """A valid decision to keep the primary evidence, not a malformed rewrite."""

    model_config = ConfigDict(extra="forbid", strict=True)
    topics: list[Topic] = Field(max_length=0)
    query: Literal[""] = ""


_INTENT_RESPONSE: TypeAdapter[IntentHint | IntentAbstention] = TypeAdapter(
    IntentHint | IntentAbstention
)


def _identifiers(text: str) -> set[str]:
    # Check unknown models and error codes too, not just SKUs in our catalog.
    return set(re.findall(r"[a-z]+[-_]?\d+(?:[-_][a-z0-9]+)*|\d+(?:\.\d+)?", text.casefold()))


def _validate(text: str, response: Any) -> IntentHint | IntentAbstention:
    raw = response.content.strip()
    if raw.startswith(("```json\n", "```\n")) and raw.endswith("```"):
        raw = raw.split("\n", 1)[1][:-3].strip()
    hint = _INTENT_RESPONSE.validate_json(raw)
    if isinstance(hint, IntentAbstention):
        return hint
    if (
        len(set(hint.topics)) != len(hint.topics)
        or re.sub(r"\s+", "", hint.query) == re.sub(r"\s+", "", text)
        or set(_requested_models(hint.query)) != set(_requested_models(text))
        or _identifiers(hint.query) != _identifiers(text)
    ):
        raise ValueError("unusable intent hint")
    return hint


def _now() -> float | None:
    with suppress(Exception):
        return monotonic()
    return None


def _elapsed_ms(started: float | None) -> int | None:
    if started is not None:
        with suppress(Exception):
            return round((monotonic() - started) * 1000)
    return None


@contextmanager
def _time_stage(elapsed: dict[str, int | None], name: str) -> Iterator[None]:
    started = _now()
    try:
        yield
    finally:
        elapsed[name] = _elapsed_ms(started)


class IntentRetry:
    """Keep all per-request state local. Never route tools or decisions from model text."""

    def __init__(self, model: Any, search: RetrieverPort, budget: float = 1.5) -> None:
        if budget <= 0:
            raise ValueError("retry budget must be positive")
        self._model = model
        self._search = search
        self._budget = budget
        self._guard = CircuitBreaker("intent_retry")

    async def retrieve(self, query: str) -> RetrievalResult:
        if len(query) > 500:
            raise ValueError("query exceeds intent budget")
        started = _now()
        elapsed: dict[str, int | None] = {
            "model_elapsed_ms": None,
            "validation_elapsed_ms": None,
            "supplemental_search_elapsed_ms": None,
        }
        stage = "cooldown"
        error = None
        # Count logical attempts at this adapter, not provider retries or billable units.
        model_calls = supplemental_searches = 0
        input_tokens = output_tokens = None
        try:
            with self._guard.attempt():
                async with asyncio.timeout(self._budget):
                    stage = "intent_model"
                    model_calls = 1
                    with _time_stage(elapsed, "model_elapsed_ms"):
                        response = await metered_invoke(self._model, PROMPT + query, "intent")
                    stage = "intent_validation"
                    with _time_stage(elapsed, "validation_elapsed_ms"):
                        input_tokens, output_tokens, _ = model_token_counts(response)
                        hint = _validate(query, response)
                    if isinstance(hint, IntentAbstention):
                        stage = "abstained"
                        return RetrievalResult(
                            hits=(), confidence=0.0, strategy="intent-abstention",
                            retry_abstained=True,
                        )
                    stage = "intent_search"
                    supplemental_searches = 1
                    with _time_stage(elapsed, "supplemental_search_elapsed_ms"):
                        result = await self._search.retrieve(hint.query)
                    stage = "finished"
                    return replace(
                        result,
                        strategy="intent-rewrite+" + result.strategy,
                        intent_topics=tuple(hint.topics),
                    )
        except (Exception, asyncio.CancelledError) as exc:
            error = type(exc).__name__
            raise
        finally:
            # Counters describe this adapter only. Neither SDK retry limits nor
            # a token report reveal how many requests reached the provider.
            usage = (input_tokens, output_tokens)
            usage_status = (
                "not_called" if not model_calls
                else "unknown" if usage == (None, None)
                else "partial" if None in usage
                else "reported"
            )
            with suppress(Exception):
                logger.info(
                    "intent retry finished",
                    extra={
                        "component": "intent_retry",
                        "stage": stage,
                        "error_type": error,
                        "model_calls": model_calls,  # Existing log consumers.
                        "logical_model_calls": model_calls,
                        "provider_attempts": None if model_calls else 0,
                        "supplemental_searches": supplemental_searches,
                        "duration_ms": _elapsed_ms(started),
                        **elapsed,
                        "usage_status": usage_status,
                        "input_tokens": input_tokens,
                        "output_tokens": output_tokens,
                    },
                )
