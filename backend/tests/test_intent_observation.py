"""Intent retry observation must not influence the retrieval decision."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from evals.intent_budget_demo import GOOD, QUERY

from backend.app.adapters.llm import intent_retry
from backend.app.adapters.llm.intent_retry import IntentRetry
from backend.app.core.circuit_breaker import CircuitOpen
from backend.app.core.model_usage import ModelUsageScope, current_model_usage

HINT = '{"topics":["care"],"query":"主刷毛发清理"}'


def _records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.message == "intent retry finished"]


@pytest.mark.parametrize(
    ("usage", "provider", "tokens", "state"),
    [
        (None, {}, (None, None), "unknown"),
        ({"input_tokens": 0}, {}, (0, None), "partial"),
        (None, {"completion_tokens": 0}, (None, 0), "partial"),
        ({"input_tokens": 0}, {"prompt_tokens": 10, "completion_tokens": 0}, (0, 0), "reported"),
        ({"input_tokens": -1, "output_tokens": False}, {}, (None, None), "unknown"),
        ({"input_tokens": 9, "output_tokens": 2}, {}, (9, 2), "reported"),
    ],
)
async def test_usage_visibility_and_local_stage_timings(
    usage: dict[str, Any] | None,
    provider: dict[str, int],
    tokens: tuple[int | None, int | None],
    state: str,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [0.0]
    monkeypatch.setattr(intent_retry, "monotonic", lambda: clock[0])

    async def invoke(prompt: str) -> SimpleNamespace:
        clock[0] += 0.012
        return SimpleNamespace(
            content=HINT,
            usage_metadata=usage,
            response_metadata={"token_usage": provider, "max_retries": 3},
        )

    async def search(query: str) -> Any:
        clock[0] += 0.028
        return GOOD

    model = AsyncMock()
    model.ainvoke.side_effect = invoke
    retriever = AsyncMock()
    retriever.retrieve.side_effect = search
    with caplog.at_level(logging.INFO):
        result = await IntentRetry(model, retriever).retrieve(QUERY)
    assert result.hits == GOOD.hits
    (record,) = _records(caplog)
    assert record.model_calls == record.logical_model_calls == 1
    assert record.provider_attempts is None
    assert (record.input_tokens, record.output_tokens) == tokens
    assert record.usage_status == state
    assert record.duration_ms == 40
    assert record.model_elapsed_ms == 12
    assert record.validation_elapsed_ms == 0
    assert record.supplemental_search_elapsed_ms == 28
    assert QUERY not in str(vars(record)) and HINT not in str(vars(record))


@pytest.mark.parametrize("broken", ["usage", "response", "field", "alternate_usage"])
async def test_broken_optional_metadata_does_not_discard_a_valid_hint_or_other_counters(
    broken: str, caplog: pytest.LogCaptureFixture
) -> None:
    class BrokenField(dict[str, int]):
        def get(self, key: str, default: Any = None) -> Any:
            if key == "input_tokens":
                raise RuntimeError(QUERY)
            return super().get(key, default)

    class Response:
        content = HINT

        @property
        def usage_metadata(self) -> dict[str, int]:
            if broken == "usage":
                raise RuntimeError(QUERY)
            if broken == "alternate_usage":
                return {}
            if broken == "field":
                return BrokenField(output_tokens=2)
            return {"input_tokens": 7, "output_tokens": 2}

        @property
        def response_metadata(self) -> dict[str, Any]:
            if broken == "response":
                raise RuntimeError(QUERY)
            if broken == "alternate_usage":
                return {"usage": {"prompt_tokens": 7, "completion_tokens": 2}}
            return {"token_usage": {"prompt_tokens": 7, "completion_tokens": 2}}

    model = AsyncMock()
    model.ainvoke.return_value = Response()
    search = AsyncMock()
    search.retrieve.return_value = GOOD
    scope = ModelUsageScope()
    token = current_model_usage.set(scope)
    try:
        with caplog.at_level(logging.INFO):
            result = await IntentRetry(model, search).retrieve(QUERY)
    finally:
        current_model_usage.reset(token)
    (record,) = _records(caplog)
    (call,) = scope.calls.values()
    assert result.intent_topics == ("care",)
    assert (record.input_tokens, record.output_tokens) == (7, 2)
    assert (call.input_tokens, call.output_tokens, call.total_tokens) == (7, 2, 9)
    assert call.stage == "intent"
    model.ainvoke.assert_awaited_once()
    assert QUERY not in caplog.text


@pytest.mark.parametrize("failure", ["log", "clock"])
async def test_telemetry_failure_does_not_replace_success_or_cancellation(
    failure: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unavailable(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("diagnostics unavailable")

    if failure == "log":
        monkeypatch.setattr(intent_retry.logger, "info", unavailable)
    else:
        monkeypatch.setattr(intent_retry, "monotonic", unavailable)
    model = AsyncMock()
    model.ainvoke.return_value = SimpleNamespace(content=HINT)
    search = AsyncMock()
    search.retrieve.return_value = GOOD
    retry = IntentRetry(model, search)
    assert (await retry.retrieve(QUERY)).hits == GOOD.hits
    search.retrieve.side_effect = asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        await retry.retrieve(QUERY)


async def test_timeout_and_open_circuit_are_not_reported_as_the_same_attempt(
    caplog: pytest.LogCaptureFixture,
) -> None:
    model = AsyncMock()
    model.ainvoke.side_effect = TimeoutError
    retry = IntentRetry(model, AsyncMock())
    with caplog.at_level(logging.INFO):
        for error in (TimeoutError, TimeoutError, CircuitOpen):
            with pytest.raises(error):
                await retry.retrieve(QUERY)
    records = _records(caplog)
    assert [r.logical_model_calls for r in records] == [1, 1, 0]
    assert [r.provider_attempts for r in records] == [None, None, 0]
    assert [r.usage_status for r in records] == ["unknown", "unknown", "not_called"]
    assert all(r.validation_elapsed_ms is None for r in records)
    assert all(r.supplemental_search_elapsed_ms is None for r in records)
    assert records[0].model_elapsed_ms is not None
    assert records[2].model_elapsed_ms is None


async def test_validation_and_supplemental_errors_keep_available_usage(
    caplog: pytest.LogCaptureFixture,
) -> None:
    model = AsyncMock()
    model.ainvoke.side_effect = [
        SimpleNamespace(content=content, usage_metadata={"input_tokens": 0})
        for content in ('{"topics":[]}', "malformed", HINT)
    ]
    search = AsyncMock()
    search.retrieve.side_effect = TimeoutError
    retry = IntentRetry(model, search)
    with caplog.at_level(logging.INFO):
        assert (await retry.retrieve(QUERY)).retry_abstained
        with pytest.raises(ValueError):
            await retry.retrieve(QUERY)
        with pytest.raises(TimeoutError):
            await retry.retrieve(QUERY)
    records = _records(caplog)
    assert [r.stage for r in records] == ["abstained", "intent_validation", "intent_search"]
    assert [r.supplemental_search_elapsed_ms is None for r in records] == [True, True, False]
    assert all(r.usage_status == "partial" and r.input_tokens == 0 for r in records)
    assert all(r.validation_elapsed_ms is not None for r in records)
