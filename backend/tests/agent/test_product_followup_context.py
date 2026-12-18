from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from backend.app.adapters.llm.fake import FakeReActEngine
from backend.app.adapters.llm.langchain_react import _model_input
from backend.app.agent.contracts import (
    AgentRequest,
    ConversationMessage,
    MemoryContext,
    ModelDraft,
    RunStatus,
)
from backend.app.agent.route_graph import contextualize_retrieval_query, route_memory_then_knowledge
from backend.app.agent.runtime import AgentRuntime
from backend.app.rag.models import Chunk, DocumentType, RetrievalResult, SearchHit


def context(*turns: tuple[str, str]) -> MemoryContext:
    return MemoryContext(
        window=tuple(
            ConversationMessage(str(index), role, content, datetime.now(UTC))
            for index, (role, content) in enumerate(turns)
        )
    )


@pytest.mark.parametrize(
    "question",
    [
        "怎么清洗",
        "这款怎么清洗",
        "怎么保养",
        "滤网多久换",
        "刷子上绕了一圈头发，咋弄？",
        "滚刷缠住了怎么办",
        "续航多久",
        "它能水洗吗",
        "那价格呢",
    ],
)
def test_short_product_followup_keeps_the_previous_user_model(question: str) -> None:
    memory = context(
        ("user", "X9-EDGE 边境介绍一下"),
        ("assistant", "X9-EDGE 适合边角清洁。"),
        ("user", question),
    )
    assert contextualize_retrieval_query(question, memory) == f"X9-EDGE {question}"


def test_followup_chain_retains_model_without_inheriting_old_questions() -> None:
    memory = context(
        ("user", "介绍 X9-EDGE"),
        ("assistant", "它适合贴边清洁。"),
        ("user", "怎么清洗"),
        ("assistant", "先断电，再清理尘盒。"),
        ("user", "多久清理一次"),
    )
    assert contextualize_retrieval_query("多久清理一次", memory) == "X9-EDGE 多久清理一次"


@pytest.mark.parametrize(
    "question",
    [
        "S8-LUNA 怎么清洗",
        "手机怎么清洗",
        "怎么清洗手机",
        "所有型号怎么清洗",
        "今天天气如何？",
        "牙刷上缠了头发怎么清理？",
    ],
)
def test_explicit_model_new_topic_and_collection_do_not_inherit_old_model(question: str) -> None:
    memory = context(("user", "介绍 X9-EDGE 机器人"), ("assistant", "X9-EDGE 适合贴边清洁。"))
    assert contextualize_retrieval_query(question, memory) == question


def test_an_unrelated_intervening_turn_breaks_product_focus() -> None:
    memory = context(
        ("user", "介绍 X9-EDGE"),
        ("assistant", "X9-EDGE 适合贴边清洁。"),
        ("user", "手机怎么清洗"),
        ("assistant", "请查看手机说明书。"),
    )
    assert contextualize_retrieval_query("怎么清洗", memory) == "怎么清洗"


def test_user_model_wins_over_other_models_mentioned_in_the_answer() -> None:
    memory = context(
        ("user", "介绍 X9-EDGE"),
        ("assistant", "X9-EDGE 适合边角，S8-LUNA 适合静音场景。"),
    )
    assert contextualize_retrieval_query("怎么清洗", memory) == "X9-EDGE 怎么清洗"


def test_a_single_recommended_product_can_supply_the_followup_subject() -> None:
    memory = context(
        ("user", "推荐一款适合墙角的扫地机器人"),
        ("assistant", "可以考虑 X9-EDGE，重点强化贴边清洁。"),
    )
    assert contextualize_retrieval_query("怎么清洗", memory) == "X9-EDGE 怎么清洗"


@pytest.mark.asyncio
async def test_ambiguous_singular_reference_asks_which_product() -> None:
    async def no_retrieval(_query: str) -> RetrievalResult:
        raise AssertionError("ambiguous singular references must ask for clarification")

    result = await route_memory_then_knowledge(
        "它怎么清洗",
        context(("user", "对比 X9-EDGE 和 S8-LUNA")),
        answer_memory=lambda _question, _context: None,
        retrieve=no_retrieval,
    )
    assert "X9-EDGE" in (result.get("memory_answer") or "")
    assert "S8-LUNA" in (result.get("memory_answer") or "")
    assert "哪" in (result.get("memory_answer") or "")


@pytest.mark.asyncio
@pytest.mark.parametrize("selected_model_available", [True, False])
@pytest.mark.parametrize("question", ["怎么清洗", "这款怎么清洗"])
async def test_followup_scope_reaches_retrieval_evidence_and_generation(
    selected_model_available: bool,
    question: str,
) -> None:
    memory = context(
        ("user", "X9-EDGE 边境介绍一下"),
        ("assistant", "X9-EDGE 适合边角清洁。"),
        ("user", question),
    )

    class Memory:
        async def build_context(self, session_id: str, subject_id: str) -> MemoryContext:
            return memory

        async def extract_best_effort(self, subject_id: str, source: ConversationMessage) -> None:
            return None

    def hit(model: str, ordinal: int) -> SearchHit:
        chunk = Chunk(
            document_id=f"00000000-0000-0000-0000-{ordinal:012d}",
            document_version="v1",
            chunk_id=f"chunk-{ordinal}",
            title=f"{model} 使用说明",
            source=f"kb://{model}",
            content=f"{model} 清洗时先关闭电源，取下尘盒并用软布清洁边刷。",
            document_type=DocumentType.TEXT,
            metadata={"model": model, "heading": "维护建议"},
        )
        return SearchHit(chunk, 0.9, 0.9, 0.9)

    class Retriever:
        queries: list[str] = []

        async def retrieve(self, query: str) -> RetrievalResult:
            self.queries.append(query)
            hits = (hit("S8-LUNA", 1),)
            if selected_model_available:
                hits += (hit("X9-EDGE", 2),)
            return RetrievalResult(hits=hits, confidence=0.95)

    retriever = Retriever()
    engine = FakeReActEngine(
        {
            question: ModelDraft(
                content="X9-EDGE 清洗时先关闭电源，取下尘盒并用软布清洁边刷。",
                # The real LangChain adapter does not supply chunk IDs. Run
                # claim-level citation binding instead of bypassing it.
            )
        }
    )
    result = await AgentRuntime(react_engine=engine, retriever=retriever, memory=Memory()).execute(
        AgentRequest("request-followup", "session-1", "user-1", "message-1", question)
    )
    assert retriever.queries == [f"X9-EDGE {question}"]
    if not selected_model_available:
        # Safe refusals are successful completed replies in the existing
        # contract; they must not invoke a model with another SKU's evidence.
        assert result.status == RunStatus.COMPLETED
        assert "不能据此推断" in result.public_content
        assert engine.requests == []
        assert result.citations == ()
        return
    assert result.status == RunStatus.COMPLETED
    assert engine.requests[0].user_text == question
    assert engine.requests[0].resolved_user_text == f"X9-EDGE {question}"
    assert f"X9-EDGE {question}" in engine.requests[0].rendered_context
    assert "S8-LUNA" not in engine.requests[0].rendered_context
    assert [citation.chunk_id for citation in result.citations] == ["chunk-2"]

    # A real prior answer contained unsupported water-washing instructions.
    # They must not be recycled as facts by the next generation call, even
    # when that same answer has also been copied into the old summary.
    contaminated = "所有型号的滤网每周清水冲洗，所有耗材通用。"
    previous = context(
        ("user", "X9-EDGE 边境介绍一下"),
        ("assistant", contaminated),
        ("user", question),
    )
    model_request = replace(
        engine.requests[0], short_term_messages=previous.window,
        conversation_summary=contaminated,
    )
    prompt = _model_input(model_request)
    assert f"本轮作答范围：X9-EDGE {question}" in prompt
    assert "X9-EDGE 边境介绍一下" in prompt
    assert contaminated not in prompt
    assert previous.window[1].content == contaminated


@pytest.mark.asyncio
@pytest.mark.parametrize("available_model", ["X9-EDGE", "S8-LUNA"])
async def test_unbound_followup_draft_uses_only_exact_model_source(available_model: str) -> None:
    memory = context(("user", "介绍 X9-EDGE"), ("assistant", "滤网每周水洗。"))

    class Memory:
        async def build_context(self, *_):
            return memory

        async def extract_best_effort(self, *_):
            return None

    source = (
        "## 5. 维护建议\n\n| 频率 | 操作 |\n| --- | --- |\n"
        "| 每次任务后 | 清除主刷、边刷毛发；检查尘盒 |\n"
        "| 每周 | 擦拭沿边和防跌落区域 |"
    )
    hit = SearchHit(Chunk(
        document_id="00000000-0000-0000-0000-000000000099", document_version="v1",
        chunk_id="maintenance", title=f"{available_model} 使用说明", source="kb://manual",
        content=source, document_type=DocumentType.MARKDOWN,
        metadata={"model": available_model, "heading": "5. 维护建议"},
    ), 0.9, 0.9, 0.9)

    class Retriever:
        async def retrieve(self, _):
            return RetrievalResult(hits=(hit,), confidence=0.95)

    unsafe = "X9-EDGE 电池容量为 99999mAh，滤网每周水洗。"
    result = await AgentRuntime(
        react_engine=FakeReActEngine({"这款怎么清洗": ModelDraft(content=unsafe)}),
        retriever=Retriever(), memory=Memory(),
    ).execute(AgentRequest("extractive", "session", "user", "msg", "这款怎么清洗"))
    assert unsafe not in result.public_content
    assert "水洗" not in result.public_content
    if available_model == "X9-EDGE":
        assert source in result.public_content
        assert "X9-EDGE" in result.public_content
        assert [citation.chunk_id for citation in result.citations] == ["maintenance"]
    else:
        assert source not in result.public_content
        assert result.citations == ()

@pytest.mark.asyncio
@pytest.mark.parametrize("choice", ["X9-EDGE", "X9-OBSIDIAN", "Edge"])
async def test_series_care_clarification_resumes_question(choice: str) -> None:
    async def no_retrieval(query: str) -> RetrievalResult:
        pytest.fail("ambiguous series should be clarified first")

    question = "冬天了，怎么保养x9"
    result = await route_memory_then_knowledge(
        question,
        context(("user", "我是谁"), ("assistant", "你叫小霞。")),
        answer_memory=lambda *_: None,
        retrieve=no_retrieval,
    )
    prompt = result["memory_answer"] or ""
    assert "X9-EDGE" in prompt and "X9-OBSIDIAN" in prompt
    window = context(("user", question), ("assistant", prompt), ("user", choice))
    model = "X9-EDGE" if choice == "Edge" else choice
    assert contextualize_retrieval_query(choice, window) == f"冬天了，怎么保养{model}"


def test_care_uses_only_unambiguous_same_series_context() -> None:
    window = context(("user", "介绍 X9-EDGE"), ("assistant", "这款适合养宠家庭。"))
    assert contextualize_retrieval_query("冬季怎么保养x9", window) == "冬季怎么保养X9-EDGE"
    assert contextualize_retrieval_query("冬季怎么保养S8", window) == "冬季怎么保养S8"
    for question in ("冬天了，怎么保养x9，电池发热", "怎么保养X9-OBSIDIAN，能拆吗"):
        assert contextualize_retrieval_query(question, context()) == question


@pytest.mark.asyncio
@pytest.mark.parametrize("repeated", [False, True])
async def test_series_overview_with_multiple_models_asks_before_retrieval(repeated: bool) -> None:
    question = "这款怎么样"
    turns = [
        ("user", "X9怎么样"),
        ("assistant", "X9-OBSIDIAN、X9-EDGE 和 X9-COMB 各有侧重。"),
    ]
    if repeated:
        turns += [("user", question), ("assistant", "现有资料不足以支持可靠结论。")]

    async def no_retrieval(_query: str) -> RetrievalResult:
        raise AssertionError("must clarify before retrieval")

    result = await route_memory_then_knowledge(
        question, context(*turns, ("user", question)),
        answer_memory=lambda *_: None, retrieve=no_retrieval,
    )
    answer = result["memory_answer"] or ""
    assert all(model in answer for model in ("X9-OBSIDIAN", "X9-EDGE", "X9-COMB"))
    assert "哪一款" in answer


def test_picking_a_variant_resumes_the_original_question() -> None:
    memory = context(
        ("user", "这款怎么样"),
        ("assistant", "刚才提到了X9-EDGE、X9-COMB。你指的是哪一款？"),
        ("user", "X9-COMB"),
    )
    assert contextualize_retrieval_query("X9-COMB", memory) == "X9-COMB 这款怎么样"


@pytest.mark.parametrize("model", ["X9-COMB", "S8-ECHO", "M6-SPOT"])
def test_one_explicit_new_model_does_not_require_clarification(model: str) -> None:
    memory = context(("user", f"介绍 {model}"), ("assistant", "这是对应机型。"))
    assert contextualize_retrieval_query("这款怎么样", memory) == f"{model} 这款怎么样"



@pytest.mark.parametrize("question", ["那这种适合养猫的吗", "那这款适合养猫家庭吗"])
def test_pet_question_keeps_the_explicit_previous_sku(question: str) -> None:
    memory = context(
        ("user", "X9-OBSIDIAN呢"),
        ("assistant", "X9-OBSIDIAN适用多房间。也可以对比X9-COMB。"),
        ("user", question),
    )
    assert contextualize_retrieval_query(question, memory) == f"X9-OBSIDIAN {question}"


@pytest.mark.parametrize(
    ("question", "accepted"),
    [("那这种适合养猫的吗", True), ("我的猫碰到充电座后一直冒烟怎么办", False),
     ("适合养猫吗？会不会伤到猫？", False), ("这款适合养猫吗", True)],
)
def test_pet_fit_fallback_does_not_intercept_safety(question: str, accepted: bool) -> None:
    from backend.app.agent.customer_skills import pet_fit_followup
    assert pet_fit_followup(question) is accepted

@pytest.mark.asyncio
@pytest.mark.parametrize("available", [True, False])
async def test_pet_followup_passes_known_sku_and_recovers_with_verified_comparison(available: bool) -> None:
    question = "那这种适合养猫的吗"
    memory = context(("user", "X9-OBSIDIAN呢"), ("assistant", "这里是曜石。"), ("user", question))

    class Memory:
        async def build_context(self, *_):
            return memory

        async def extract_best_effort(self, *_):
            return None

    def evidence(model, index, body):
        chunk = Chunk(
            document_id=f"00000000-0000-0000-0000-{index:012d}", document_version="v1",
            chunk_id=f"fit-{index}", title=f"{model} 使用说明", source=f"kb://{model}",
            content=body, document_type=DocumentType.TEXT,
            metadata={"model":model,"heading":f"{model} 曜石使用说明 > 型号定位"},
        )
        return SearchHit(chunk, .92, .92, .92)

    primary = evidence("X9-OBSIDIAN", 1, "| 适合场景 | 大户型、多房间、宠物家庭、高频深度清洁 |")
    alternate = evidence("X9-COMB", 2, "用于硬质地面的日常干扫。宠物毛发较多时，分段胶刷更便于清理轴端积毛。")
    calls = []

    class Retriever:
        async def retrieve(self, query):
            calls.append(query)
            if query.startswith("X9-COMB"):
                return RetrievalResult(hits=(alternate,) if available else (), confidence=.91 if available else 0)
            return RetrievalResult(hits=(primary,), confidence=.92)

    engine = FakeReActEngine({question: ModelDraft(content="X9-OBSIDIAN 零缠绕，一级净化，猫砂清理率 99.9%。")})
    result = await AgentRuntime(react_engine=engine, retriever=Retriever(), memory=Memory()).execute(
        AgentRequest("request-pet", "session-1", "user-1", "message-1", question)
    )
    assert calls == [f"X9-OBSIDIAN {question}", "X9-COMB 宠物毛发 适用场景"]
    assert engine.requests and "X9-OBSIDIAN" in engine.requests[0].resolved_user_text
    assert "曜石" in result.public_content and "宠物家庭" in result.public_content
    assert "99.9%" not in result.public_content
    assert ("梳影" in result.public_content) is available
    assert {c.chunk_id for c in result.citations} == ({"fit-1", "fit-2"} if available else {"fit-1"})

@pytest.mark.asyncio
@pytest.mark.parametrize("question", ["X9-OBSIDIAN 呢", "X9-OBSIDIAN呢？", "曜石呢"])
async def test_bare_sku_overview_reads_the_correct_manual(question: str) -> None:
    def hit(model, i, row):
        return SearchHit(Chunk(
            document_id=f"00000000-0000-0000-0000-{i:012d}", document_version="v1",
            chunk_id=f"overview-{i}", title=f"{model} 使用说明", source=f"kb://{model}",
            content=row, document_type=DocumentType.TEXT,
            metadata={"model":model,"heading":"使用说明 > 型号定位"},
        ),.95,.95,.95)

    source = hit("X9-OBSIDIAN", 1, "| 已确认功能 | 全屋激光建图、双旋拖布、地毯识别、自动上下水接口 |\n| 项目内建议价格 | 4299元 |")
    wrong = hit("X9-EDGE", 2, "| 已确认功能 | 贴边清洁、毫米级识别 |")

    class Retriever:
        async def retrieve(self, resolved):
            assert resolved == "X9-OBSIDIAN 使用说明 型号定位 介绍"
            return RetrievalResult(hits=(wrong,source), confidence=.95)

    engine = FakeReActEngine({})
    for i in range(2):
        result = await AgentRuntime(react_engine=engine,retriever=Retriever()).execute(
            AgentRequest(f"req-{i}", "example", "example-owner", f"msg-{i}", question)
        )
        assert result.model_name == "deterministic-model-overview"
        assert "双旋拖布" in result.public_content and "4299" not in result.public_content
        assert "X9-EDGE" not in result.public_content
        assert [c.chunk_id for c in result.citations] == ["overview-1"]
    assert not engine.requests


@pytest.mark.parametrize("question", ["X9-OBSIDIAN 能拖地吗", "X9-OBSIDIAN 冒烟了", "X9-OBSIDIANN 呢"])
def test_specific_or_unknown_sku_does_not_become_overview(question: str) -> None:
    from backend.app.agent.route_graph import short_model_overview
    assert short_model_overview(question) is None

@pytest.mark.asyncio
@pytest.mark.parametrize("available", [True, False])
async def test_m6_bare_pet_followup_works_when_vector_search_degrades(available: bool) -> None:
    question = "适合养猫吗"
    memory = context(("user", "M6-SPOT?"), ("assistant", "方糖适合点扫。"), ("user", question))
    class Memory:
        async def build_context(self,*_): return memory
        async def extract_best_effort(self,*_): return None

    def hit(model, i, body):
        return SearchHit(Chunk(
            document_id=f"00000000-0000-0000-0000-{i:012d}", document_version="v1",
            chunk_id=f"spot-fit-{i}", title=f"{model} 使用说明", source=f"kb://{model}",
            content=body, document_type=DocumentType.TEXT, metadata={"heading":f"{model} > 适合什么任务"},
        ), .6, .6, .6)
    spot=hit("M6-SPOT",1,"餐桌下少量干碎屑，人在场。不是整屋自动清扫。不包括地毯中的毛发。")
    comb=hit("X9-COMB",2,"用于硬质地面的日常干扫。宠物毛发较多时，分段胶刷便于清理。")
    calls=[]
    class Retriever:
        async def retrieve(self,q):
            calls.append(q)
            return RetrievalResult(
                hits=(spot,) if len(calls)==1 else ((comb,) if available else ()),
                confidence=.60, degraded_dependencies=("vector_store",),
            )
    engine=FakeReActEngine({})
    result=await AgentRuntime(react_engine=engine,retriever=Retriever(),memory=Memory()).execute(
        AgentRequest("req-fit","synthetic","owner","m",question)
    )
    assert calls==["M6-SPOT 适合养猫吗","X9-COMB 宠物毛发 分段胶刷 适合什么任务"]
    assert "不建议把方糖" in result.public_content
    assert ("梳影" in result.public_content) is available
    assert {c.chunk_id for c in result.citations}==({"spot-fit-1","spot-fit-2"} if available else {"spot-fit-1"})
    assert not engine.requests
