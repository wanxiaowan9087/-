"""An explicit decision not to rewrite is not a retrieval failure."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from evals.intent_budget_demo import GOOD, QUERY, WEAK

from backend.app.adapters.llm.fake import FakeReActEngine
from backend.app.adapters.llm.intent_retry import IntentRetry
from backend.app.agent.contracts import AgentRequest
from backend.app.agent.runtime import AgentRuntime
from backend.app.rag.retrieval import LowConfidenceRetryRetriever


@pytest.mark.parametrize(
    "content",
    ['{"topics":[]}', '{"topics":[],"query":""}', '```json\n{"topics":[]}\n```'],
)
@pytest.mark.parametrize("has_hits", [False, True])
async def test_abstention_retains_the_primary_instance_without_an_extra_search(
    content: str, has_hits: bool, caplog: pytest.LogCaptureFixture
) -> None:
    initial = replace(
        GOOD if has_hits else WEAK,
        confidence=0.1 if has_hits else 0.0,
        strategy="original",
        degraded_dependencies=("existing",),
        intent_topics=("care",),
    )
    primary = AsyncMock()
    primary.retrieve.return_value = initial
    model = AsyncMock()
    model.ainvoke.return_value = SimpleNamespace(content=content)
    supplemental = AsyncMock()
    route = LowConfidenceRetryRetriever(primary, IntentRetry(model, supplemental))
    with caplog.at_level(logging.INFO):
        result = await route.retrieve(QUERY)

    assert result is initial
    primary.retrieve.assert_awaited_once_with(QUERY)
    model.ainvoke.assert_awaited_once()
    supplemental.retrieve.assert_not_awaited()
    (record,) = [r for r in caplog.records if r.message == "intent retry finished"]
    assert record.stage == "abstained" and record.error_type is None
    assert record.model_calls == 1 and record.supplemental_searches == 0
    assert record.input_tokens is None and record.output_tokens is None
    assert "query rewrite degraded" not in caplog.text
    assert "query rewrite retry completed" not in caplog.text
    assert QUERY not in caplog.text


@pytest.mark.parametrize(
    "malformed",
    [
        "[]",
        "{}",
        '{"topics":null}',
        '{"topics":[],"query":null}',
        '{"topics":[],"query":"换一个问题"}',
        '{"topics":["care"],"query":""}',
        '{"topics":["care"]}',
        '{"topics":[],"tool":"select"}',
    ],
)
async def test_malformed_responses_are_still_validation_failures(
    malformed: str, caplog: pytest.LogCaptureFixture
) -> None:
    primary = AsyncMock()
    primary.retrieve.return_value = WEAK
    model = AsyncMock()
    model.ainvoke.return_value = SimpleNamespace(content=malformed)
    supplemental = AsyncMock()
    with caplog.at_level(logging.INFO):
        result = await LowConfidenceRetryRetriever(
            primary, IntentRetry(model, supplemental)
        ).retrieve(QUERY)

    assert result.degraded_dependencies == ("query_rewrite",)
    supplemental.retrieve.assert_not_awaited()
    (record,) = [r for r in caplog.records if r.message == "intent retry finished"]
    assert record.stage == "intent_validation" and record.error_type is not None
    assert record.model_calls == 1
    assert QUERY not in caplog.text


async def test_abstain_is_a_successful_model_response_for_metering_and_circuit_recovery(
    caplog: pytest.LogCaptureFixture,
) -> None:
    abstain = SimpleNamespace(
        content='{"topics":[]}',
        response_metadata={"token_usage": {"prompt_tokens": 0, "completion_tokens": 7}},
    )
    primary = AsyncMock()
    primary.retrieve.return_value = WEAK
    model = AsyncMock()
    model.ainvoke.side_effect = [TimeoutError(), abstain, TimeoutError(), abstain]
    supplemental = AsyncMock()
    route = LowConfidenceRetryRetriever(primary, IntentRetry(model, supplemental))
    with caplog.at_level(logging.INFO):
        results = [await route.retrieve(QUERY) for _ in range(4)]

    assert results[1] is results[3] is WEAK
    assert model.ainvoke.await_count == 4
    supplemental.retrieve.assert_not_awaited()
    records = [r for r in caplog.records if r.message == "intent retry finished"]
    assert [r.stage for r in records] == ["intent_model", "abstained"] * 2
    assert [(r.input_tokens, r.output_tokens) for r in records] == [(None, None), (0, 7)] * 2


async def test_runtime_does_not_generate_or_report_a_failure_when_no_evidence_and_abstained() -> (
    None
):
    primary = AsyncMock()
    primary.retrieve.return_value = WEAK
    model = AsyncMock()
    model.ainvoke.return_value = SimpleNamespace(content='{"topics":[],"query":""}')
    supplemental = AsyncMock()
    engine = FakeReActEngine()
    runtime = AgentRuntime(
        react_engine=engine,
        retriever=LowConfidenceRetryRetriever(primary, IntentRetry(model, supplemental)),
    )
    result = await runtime.execute(AgentRequest("req", "session", "owner", "user", QUERY))
    assert not engine.requests and not result.citations
    assert "query_rewrite" not in result.degraded_dependencies
    model.ainvoke.assert_awaited_once()
    supplemental.retrieve.assert_not_awaited()


async def test_search_cancellation_is_counted_but_not_converted_to_abstention(
    caplog: pytest.LogCaptureFixture,
) -> None:
    model = AsyncMock()
    model.ainvoke.return_value = SimpleNamespace(
        content='{"topics":["care"],"query":"主刷毛发清理"}',
        usage_metadata={"input_tokens": 31},
    )
    supplemental = AsyncMock()
    supplemental.retrieve.side_effect = asyncio.CancelledError
    with caplog.at_level(logging.INFO), pytest.raises(asyncio.CancelledError):
        await IntentRetry(model, supplemental).retrieve(QUERY)
    (record,) = [r for r in caplog.records if r.message == "intent retry finished"]
    assert (record.stage, record.model_calls, record.supplemental_searches) == (
        "intent_search",
        1,
        1,
    )
    assert record.error_type == "CancelledError"
    assert (record.input_tokens, record.output_tokens) == (31, None)
