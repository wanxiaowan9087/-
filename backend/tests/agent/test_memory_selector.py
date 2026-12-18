from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace

import pytest

from backend.app.adapters.llm.memory_selector import GroundedMemorySelector
from backend.app.agent.contracts import LongTermFact, MemoryContext, MemoryType
from backend.app.agent.route_graph import route_memory_then_knowledge
from backend.app.core.model_usage import ModelUsageScope, current_model_usage
from backend.app.rag.models import RetrievalResult


@dataclass
class FakeReply:
    content: str


class FakeModel:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.calls = 0

    async def ainvoke(self, _prompt: str) -> FakeReply:
        self.calls += 1
        return FakeReply(self.reply)


def context_for(name: str) -> MemoryContext:
    return MemoryContext(facts=(LongTermFact(
        memory_id="memory-1", memory_type=MemoryType.USER_FACT,
        content=f"我的名字是{name}", confidence=.9,
        source_message_id="message-1",
    ),))


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("我喜欢什么颜色？", "绿色"),
        ("你还记得我喜欢的颜色是什么吗？", "绿色"),
        ("我是小霞吗？", "小霞"),
        ("那我呢？", "想问"),
    ],
)
async def test_specific_recall_is_scoped_even_when_model_would_pick_another_fact(
    question: str, expected: str,
) -> None:
    from backend.app.agent.runtime import answer_memory_intent

    model = FakeModel('{"index": 0}')
    ctx = MemoryContext(facts=(
        LongTermFact("pet", MemoryType.USER_FACT, "我家养了两只猫", 0.9, "1"),
        LongTermFact("old", MemoryType.PREFERENCE, "我喜欢白色", 0.9, "2", active=False),
        LongTermFact("time", MemoryType.PREFERENCE, "我喜欢白天清扫", 0.9, "3"),
        LongTermFact("color", MemoryType.PREFERENCE, "我喜欢绿色", 0.9, "4"),
        *context_for("小霞").facts,
    ))

    async def unreachable(_query: str) -> RetrievalResult:
        pytest.fail("explicit recall should not search product manuals")

    result = await route_memory_then_knowledge(
        question, ctx, answer_memory=answer_memory_intent,
        memory_fallback=GroundedMemorySelector(model), retrieve=unreachable,
    )
    answer = result["memory_answer"]
    assert answer and expected in answer
    assert all(word not in answer for word in ("两只猫", "白色", "白天"))
    assert model.calls == 0


def test_out_of_catalog_device_label_is_personal_memory_only() -> None:
    from backend.app.agent.route_graph import contextualize_retrieval_query
    from backend.app.agent.runtime import answer_memory_intent

    ctx = MemoryContext(facts=(
        LongTermFact("label", MemoryType.USER_FACT, "My device is Model-A.", 0.9, "1"),
    ))
    assert "Model-A" in (answer_memory_intent("我用的是什么型号？", ctx) or "")
    assert "之前记下的型号是 Model-A" in (answer_memory_intent("我用的是Model-B吗？", ctx) or "")
    question = "我的设备怎么清洗？"
    assert contextualize_retrieval_query(question, ctx) == question


def test_profile_does_not_infer_a_missing_color_or_treat_a_model_as_a_name() -> None:
    from backend.app.agent.runtime import answer_memory_intent

    ctx = context_for("小霞")
    assert "还没有记下" in (answer_memory_intent("我喜欢什么颜色？", ctx) or "")
    for request in ("我是X9-EDGE吗？", "我是不是应该选S8-AIR？", "我喜欢白色，推荐哪款？"):
        assert answer_memory_intent(request, ctx) is None


@pytest.mark.asyncio
async def test_unrecognized_personal_question_uses_only_own_grounded_memory() -> None:
    model = FakeModel('{"index": 0}')
    retriever_calls = 0

    async def retrieve(_query: str) -> RetrievalResult:
        nonlocal retriever_calls
        retriever_calls += 1
        return RetrievalResult(hits=(), confidence=0)

    result = await route_memory_then_knowledge(
        "我是小明吗？", context_for("小明"),
        answer_memory=lambda _question, _context: None,
        memory_fallback=GroundedMemorySelector(model), retrieve=retrieve,
    )
    assert result["route"] == "memory"
    assert "小明" in result["memory_answer"]
    assert "不能据此确认" not in result["memory_answer"]
    assert "小明吗" not in result["memory_answer"]
    assert model.calls == 0
    assert retriever_calls == 0

    other = await route_memory_then_knowledge(
        "我是小明吗？", context_for("小红"),
        answer_memory=lambda _question, _context: None,
        memory_fallback=GroundedMemorySelector(FakeModel('{"index": 0}')),
        retrieve=retrieve,
    )
    assert "小红" in other["memory_answer"]
    assert "不能据此确认" in other["memory_answer"]
    assert "小明吗" not in other["memory_answer"]


@pytest.mark.parametrize(
    "question",
    [
        "我的设备怎么清洗？",
        "我这款平时怎么清洗？",
        "我这台X9-EDGE续航多久？",
        "我想问一下X9-EDGE的价格是多少？",
        "我家养猫适合用哪款？",
        "我家不大，养了两只猫，预算三千左右，哪款合适？",
    ],
)
async def test_product_help_does_not_spend_a_memory_call_or_answer_with_a_pet(question: str):
    from backend.app.agent.runtime import answer_memory_intent

    model = FakeModel('{"index": 0}')
    context = MemoryContext(facts=(
        LongTermFact("pet", MemoryType.USER_FACT, "我家养了两只猫", 0.9, "first"),
        LongTermFact("device", MemoryType.USER_FACT, "我的型号是X9-EDGE", 0.9, "second"),
    ))
    queries: list[str] = []

    async def retrieve(query: str) -> RetrievalResult:
        queries.append(query)
        return RetrievalResult(hits=(), confidence=0)

    result = await route_memory_then_knowledge(
        question, context, answer_memory=answer_memory_intent,
        memory_fallback=GroundedMemorySelector(model), retrieve=retrieve,
    )
    assert result["memory_answer"] is None
    assert model.calls == 0
    expected = f"X9-EDGE {question}" if question.startswith("我的设备") else question
    assert queries == [expected]


@pytest.mark.asyncio
async def test_unavailable_or_unrelated_memory_does_not_create_fake_answer() -> None:
    model = FakeModel('{"index": -1}')
    selector = GroundedMemorySelector(model)
    assert "还没有记下" in (await selector("我是小明吗？", MemoryContext()) or "")
    assert model.calls == 0
    assert await selector("我想买哪款机器人？", context_for("小明")) is None
    assert model.calls == 0
    assert "小明" in (await selector("我是小明吗？", context_for("小明")) or "")
    assert model.calls == 0

    broken = GroundedMemorySelector(FakeModel("not json"))
    assert await broken("你记得我喜欢什么吗？", context_for("小明")) is None

    assert await selector("你记得我喜欢什么吗？", context_for("小明")) is None
    assert model.calls == 1


@pytest.mark.asyncio
async def test_existing_direct_memory_route_has_no_extra_model_latency() -> None:
    model = FakeModel('{"index": 0}')

    async def unreachable(_query: str) -> RetrievalResult:
        raise AssertionError("retrieval must not run")

    result = await route_memory_then_knowledge(
        "我的名字是什么？", context_for("小明"),
        answer_memory=lambda _question, _context: "你叫小明。",
        memory_fallback=GroundedMemorySelector(model), retrieve=unreachable,
    )
    assert result["memory_answer"] == "你叫小明。"
    assert model.calls == 0


@pytest.mark.asyncio
async def test_missing_identity_fact_gets_honest_memory_answer() -> None:
    model = FakeModel('{"index": 0}')

    async def unreachable(_query: str) -> RetrievalResult:
        raise AssertionError("identity question must not search product documents")

    result = await route_memory_then_knowledge(
        "我是小明吗？", MemoryContext(),
        answer_memory=lambda _question, _context: None,
        memory_fallback=GroundedMemorySelector(model), retrieve=unreachable,
    )
    assert result["route"] == "memory"
    assert "还没有记下" in result["memory_answer"]
    assert model.calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("times_out", [False, True])
async def test_only_actual_memory_model_calls_are_metered(times_out: bool) -> None:
    class SelectorModel:
        model_name = "qwen-test"
        calls = 0

        async def ainvoke(self, _prompt: str) -> SimpleNamespace:
            self.calls += 1
            if times_out:
                raise TimeoutError
            return SimpleNamespace(
                content='{"index": 0}',
                usage_metadata={"input_tokens": 21, "output_tokens": 5},
            )

    model = SelectorModel()
    selector = GroundedMemorySelector(model)
    scope = ModelUsageScope()
    token = current_model_usage.set(scope)
    try:
        context = context_for("小明")
        assert "小明" in (await selector("我是小明吗？", context) or "")
        assert not scope.calls
        answer = await selector("你还记得我叫什么吗？", context)
    finally:
        current_model_usage.reset(token)
    assert model.calls == 1
    (call,) = scope.calls.values()
    assert (call.stage, call.model) == ("memory", "qwen-test")
    assert "小明" not in repr(call)
    if times_out:
        assert answer is None
        assert call.total_tokens is None
    else:
        assert "小明" in (answer or "")
        assert (call.input_tokens, call.output_tokens, call.total_tokens) == (21, 5, 26)
