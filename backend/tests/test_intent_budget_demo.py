import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from evals.intent_budget_demo import GOOD, QUERY, WEAK

from backend.app.adapters.llm.intent_retry import IntentRetry
from backend.app.rag.retrieval import LowConfidenceRetryRetriever


@pytest.mark.parametrize(
    "content",
    [
        "not JSON",
        '{"topics":["care"],"query":"X9-EDGE 清理主刷"}',
        '{"topics":["unknown"],"query":"清理毛发"}',
        '{"topics":["fault"],"query":"清理毛发","tool":"other"}',
    ],
)
async def test_bad_hint_keeps_first_result_without_extra_search(content):
    model = AsyncMock()
    model.ainvoke.return_value = SimpleNamespace(content=content)
    search = AsyncMock()
    primary = AsyncMock()
    primary.retrieve.return_value = WEAK
    route = LowConfidenceRetryRetriever(primary, IntentRetry(model, search))
    result = await route.retrieve(QUERY)
    assert result.hits == WEAK.hits
    assert "query_rewrite" in result.degraded_dependencies
    search.retrieve.assert_not_awaited()


async def test_strong_primary_never_needs_llm():
    model = AsyncMock()
    primary = AsyncMock()
    primary.retrieve.return_value = GOOD
    route = LowConfidenceRetryRetriever(primary, IntentRetry(model, AsyncMock()))
    assert await route.retrieve("如何清理主刷毛发？") == GOOD
    model.ainvoke.assert_not_awaited()


async def test_retrieval_and_inference_share_one_deadline():
    model = AsyncMock()
    model.ainvoke.return_value = SimpleNamespace(content='{"topics":["care"],"query":"清理毛发"}')
    search = AsyncMock()

    async def stalled(query):
        await asyncio.Event().wait()

    search.retrieve.side_effect = stalled
    with pytest.raises(TimeoutError):
        await IntentRetry(model, search, 0.02).retrieve(QUERY)
    search.retrieve.assert_awaited_once()


async def test_client_cancellation_is_not_a_retry():
    model = AsyncMock()
    model.ainvoke.side_effect = asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        await IntentRetry(model, AsyncMock()).retrieve(QUERY)
    model.ainvoke.assert_awaited_once()


@pytest.mark.parametrize(
    "content",
    [
        '{"topics":["care"],"query":"X9-EDGE 预算5000元 主刷"}',
        '{"topics":["care","care"],"query":"X9-EDGE 预算3000元 主刷"}',
        '{"topics":["care"],"query":"X9-EDGE 主刷"}',
        '{"topics":[],"query":"X9-EDGE 预算3000元 主刷"}',
    ],
)
async def test_rewrite_cannot_change_explicit_constraints(content):
    model = AsyncMock()
    model.ainvoke.return_value = SimpleNamespace(content=content)
    search = AsyncMock()
    with pytest.raises(ValueError):
        await IntentRetry(model, search).retrieve("X9-EDGE 预算3000元 刷头")
    search.retrieve.assert_not_awaited()


async def test_joint_rewrite_supplements_guidance_without_changing_question(caplog):
    import logging

    from backend.app.agent.customer_skills import plan_support

    primary = AsyncMock()
    primary.retrieve.return_value = WEAK
    model = AsyncMock()
    model.ainvoke.return_value = SimpleNamespace(
        content='{"topics":["care","power"],"query":"清理主刷毛发与电池保养"}',
        usage_metadata={"input_tokens": 80, "output_tokens": 22},
    )
    search = AsyncMock()
    search.retrieve.return_value = GOOD
    retriever = LowConfidenceRetryRetriever(primary, IntentRetry(model, search))
    with caplog.at_level(logging.INFO):
        result = await retriever.retrieve(QUERY)
    assert result.intent_topics == ("care", "power")
    assert [s.key for s in plan_support("清洗", result.intent_topics).skills] == ["care", "power"]
    primary.retrieve.assert_awaited_once_with(QUERY)
    search.retrieve.assert_awaited_once_with("清理主刷毛发与电池保养")
    model.ainvoke.assert_awaited_once()
    record = next(r for r in caplog.records if r.message == "intent retry finished")
    assert (record.input_tokens, record.output_tokens) == (80, 22)
    assert QUERY not in caplog.text


async def test_consecutive_timeouts_skip_model_on_third_attempt():
    primary = AsyncMock()
    primary.retrieve.return_value = WEAK
    model = AsyncMock()
    model.ainvoke.side_effect = TimeoutError
    retry = IntentRetry(model, AsyncMock())
    retriever = LowConfidenceRetryRetriever(primary, retry)
    for _ in range(3):
        assert (await retriever.retrieve(QUERY)).hits == WEAK.hits
    assert model.ainvoke.await_count == 2


async def test_runtime_delivers_topics_to_generation_but_keeps_user_message():
    from backend.app.adapters.llm.fake import FakeReActEngine
    from backend.app.agent.contracts import AgentRequest
    from backend.app.agent.runtime import AgentRuntime

    primary = AsyncMock()
    primary.retrieve.return_value = WEAK
    model = AsyncMock()
    model.ainvoke.return_value = SimpleNamespace(
        content='{"topics":["care","power"],"query":"清理主刷毛发与电池保养"}'
    )
    search = AsyncMock()
    search.retrieve.return_value = GOOD
    engine = FakeReActEngine(default_content=GOOD.hits[0].chunk.content)
    runtime = AgentRuntime(
        react_engine=engine,
        retriever=LowConfidenceRetryRetriever(primary, IntentRetry(model, search)),
    )
    result = await runtime.execute(AgentRequest("r", "s", "u", "m", QUERY))
    assert len(engine.requests) == 1
    assert engine.requests[0].intent_topics == ("care", "power")
    assert engine.requests[0].user_text == QUERY
    assert "清理主刷毛发与电池保养" not in engine.requests[0].rendered_context
    assert result.citations
    assert result.public_content == GOOD.hits[0].chunk.content


async def test_intent_cannot_admit_wrong_sku():
    from dataclasses import replace

    primary = AsyncMock()
    primary.retrieve.return_value = WEAK
    model = AsyncMock()
    model.ainvoke.return_value = SimpleNamespace(
        content='{"topics":["care"],"query":"X9-EDGE 清理主刷毛发"}'
    )
    search = AsyncMock()
    wrong_chunk = replace(GOOD.hits[0].chunk, content="S8-LUNA 清理主刷毛发。")
    search.retrieve.return_value = replace(GOOD, hits=(replace(GOOD.hits[0], chunk=wrong_chunk),))
    route = LowConfidenceRetryRetriever(primary, IntentRetry(model, search))
    result = await route.retrieve("X9-EDGE 刷子上绕了一圈头发")
    assert result is WEAK
    assert not result.intent_topics


@pytest.mark.parametrize(
    ("metadata", "provider", "expected"),
    [
        (None, {"prompt_tokens": 72, "completion_tokens": 18}, (72, 18)),
        ({"input_tokens": 0}, {"input_tokens": 99, "output_tokens": 17}, (0, 17)),
        ({"input_tokens": False, "output_tokens": -1}, {}, (None, None)),
        (None, {"input_tokens": 91, "output_tokens": 13}, (91, 13)),
        (None, {}, (None, None)),
    ],
)
async def test_retry_usage_is_complete_or_explicitly_unknown(caplog, metadata, provider, expected):
    import logging

    model = AsyncMock()
    model.ainvoke.return_value = SimpleNamespace(
        content='{"topics":["care"],"query":"清理主刷毛发"}',
        usage_metadata=metadata,
        response_metadata={"token_usage": provider},
    )
    search = AsyncMock()
    search.retrieve.return_value = GOOD
    with caplog.at_level(logging.INFO):
        result = await IntentRetry(model, search).retrieve(QUERY)
    assert result.intent_topics == ("care",)
    record = next(r for r in caplog.records if r.message == "intent retry finished")
    assert (record.input_tokens, record.output_tokens) == expected
    model.ainvoke.assert_awaited_once()
    assert QUERY not in caplog.text
