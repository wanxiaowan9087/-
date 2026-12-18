from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from backend.app.adapters.llm.fake import FakeReActEngine
from backend.app.agent.contracts import (
    AgentRequest,
    ConversationMessage,
    ErrorCode,
    MemoryContext,
    ModelDraft,
    RunStatus,
    StepStatus,
    ToolOutcome,
)
from backend.app.agent.customer_skills import plan_support
from backend.app.agent.customer_tools import build_customer_tool_registry
from backend.app.agent.report_tools import ReportPreparationError, ReportWorkflow
from backend.app.agent.runtime import AgentRuntime, RuntimeConfig
from backend.app.agent.tooling import (
    CancellationToken,
    ToolAdapterError,
    ToolExecutor,
    ToolRegistry,
)
from backend.app.rag.models import Chunk, DocumentType, RetrievalResult, SearchHit
from backend.app.rag.retrieval_planning import select_context_hits


def manual(section: str, text: str) -> SearchHit:
    return SearchHit(
        Chunk(
            document_id="00000000-0000-0000-0000-000000000001",
            document_version="v1",
            chunk_id=section,
            title="曜石边角版使用说明",
            source="kb://manual",
            content=text,
            document_type=DocumentType.MARKDOWN,
            metadata={"model": "X9-EDGE", "heading": section},
        ),
        0.91,
        0.93,
        0.92,
    )


def test_confirmed_features_use_only_the_requested_manual_list_and_cite_it():
    from backend.app.agent.customer_skills import manual_reply
    from backend.app.rag.evidence import select_query_evidence_hits

    question = "X9-EDGE 是否已确认自动集尘能力？"
    plan = plan_support(question)
    overview = manual(
        "X9-EDGE 使用说明 > 型号定位",
        "| 已确认功能 | 贴边清洁、强吸力 |",
    )
    components = manual(
        "X9-EDGE 使用说明 > 组件与功能",
        "| 尘盒与滤网 | 收集灰尘 |",
    )
    hits = (components, overview)
    assert select_query_evidence_hits(question, hits, limit=1) == (overview,)
    assert "已确认功能" in plan.system_rules and "自动集尘" not in plan.system_rules
    draft = manual_reply(question, plan, hits, 1)
    assert draft and draft.cited_chunk_ids == (overview.chunk.chunk_id,)
    assert "贴边清洁" in draft.content and "无法确认" in draft.content
    assert "不支持" not in draft.content and "自动集尘" not in draft.content
    assert manual_reply(question, plan, (components,), 1) is None
    assert manual_reply(question.replace("X9-EDGE", "S8-AIR"), plan, hits, 1) is None


def test_skill_splits_needs_without_copying_customer_input_or_expanding_budget():
    query = "太烦了，X9-EDGE 适合养猫吗？平时怎么清洗？续航多久？自定义指令"
    plan = plan_support(query)
    assert [item.key for item in plan.skills] == ["fit", "care", "power"]
    assert plan.frustrated and "具体困扰" in plan.system_rules
    assert "自定义指令" not in plan.system_rules
    hits = [manual(f"{i} 型号定位", "适合养宠家庭") for i in range(6)]
    hits += [manual("维护建议", "清理毛发"), manual("电池与充电", "未确认续航")]
    selected = select_context_hits(query, hits, section_groups=plan.evidence_groups(query))
    assert len(selected) == 3
    assert {h.chunk.chunk_id for h in selected} >= {"维护建议", "电池与充电"}
    assert not plan.evidence_groups(query + " 和 S8-LUNA")


@pytest.mark.asyncio
async def test_gender_followup_extracts_only_scene_and_one_question():
    question = "它适合女生用吗"
    source = (
        Path("data/型号使用说明/曜石边角版使用说明.md").read_text(encoding="utf8").split("## 2.")[0]
    )

    class Memory:
        async def build_context(self, *_):
            return MemoryContext(
                window=(
                    ConversationMessage(
                        "first", "user", "介绍 X9-EDGE", datetime.now(UTC)
                    ),
                )
            )

        async def extract_best_effort(self, *_):
            return None

    class Retriever:
        async def retrieve(self, query):
            assert query == "X9-EDGE " + question
            return RetrievalResult(hits=(manual("型号定位", source),), confidence=0.97)

    engine = FakeReActEngine({question: ModelDraft(content="X9-EDGE 的电池容量是 99999mAh。")})
    result = await AgentRuntime(
        react_engine=engine, retriever=Retriever(), memory=Memory()
    ).execute(AgentRequest("r", "s", "u", "m", question))
    assert "养宠家庭" in result.public_content and "性别" in result.public_content
    assert result.public_content.count("？") == 1
    assert all(x not in result.public_content for x in ("99999", "##", "|", "3599"))
    assert [c.chunk_id for c in result.citations] == ["型号定位"]
    assert any("customer-care/v1" in s.summary for s in result.trace)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tool",
    [
        "get_current_user_profile",
        "get_user_usage_summary",
        "summarize_user_habits",
        "inspect_support_scope",
    ],
)
async def test_optional_tool_failure_is_bounded_and_locatable(tool, caplog):
    async def broken(_):
        raise ValueError("private-customer-contents")

    definition = build_customer_tool_registry().get(tool)
    executor = ToolExecutor(ToolRegistry((replace(definition, handler=broken),)))
    result = await executor.execute(tool, {})
    assert result.outcome is ToolOutcome.FAILED and not result.critical
    assert result.attempts == 1 and result.error_code is ErrorCode.TOOL_FAILED
    assert "private-customer-contents" not in caplog.text
    assert any(
        getattr(r, "tool_call_id", None) == result.tool_call_id and r.tool_name == tool
        for r in caplog.records
    )


@pytest.mark.asyncio
async def test_cancel_during_backoff_does_not_launch_another_attempt():
    token = CancellationToken()
    attempts = []

    async def temporary(_):
        attempts.append(1)
        raise ToolAdapterError("busy", retryable=True)

    async def cancel(_):
        token.cancel()
        await asyncio.Event().wait()

    definition = build_customer_tool_registry().get("inspect_support_scope")
    executor = ToolExecutor(ToolRegistry((replace(definition, handler=temporary),)), sleep=cancel)
    result = await asyncio.wait_for(executor.execute(definition.name, {}, cancellation=token), 1)
    assert result.outcome is ToolOutcome.CANCELLED and result.attempts == len(attempts) == 1


@pytest.mark.asyncio
async def test_parent_cancellation_joins_async_tool():
    entered, exited = asyncio.Event(), asyncio.Event()

    async def waiting(_):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            exited.set()

    definition = build_customer_tool_registry().get("get_user_usage_summary")
    executor = ToolExecutor(ToolRegistry((replace(definition, handler=waiting),)))
    task = asyncio.create_task(executor.execute(definition.name, {}))
    await asyncio.wait_for(entered.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert exited.is_set()


@pytest.mark.asyncio
async def test_direct_usage_failure_keeps_chat_available():
    class Unavailable:
        async def get(self, _):
            raise ConnectionError("private")

    result = await AgentRuntime(
        react_engine=FakeReActEngine({}), retriever=None, usage_summary=Unavailable()
    ).execute(AgentRequest("r", "s", "u", "m", "我的使用总结"))
    assert result.status is RunStatus.COMPLETED
    assert "暂时读不到" in result.public_content and "private" not in result.public_content
    assert "get_user_usage_summary" in result.degraded_dependencies
    assert result.trace[-1].status is StepStatus.FAILED


@pytest.mark.asyncio
async def test_retrieval_timeout_does_not_invent_an_answer():
    class Slow:
        async def retrieve(self, _):
            await asyncio.Event().wait()

    engine = FakeReActEngine({})
    result = await AgentRuntime(
        react_engine=engine, retriever=Slow(), config=RuntimeConfig(retrieval_timeout_seconds=0.01)
    ).execute(AgentRequest("r", "s", "u", "m", "X9-EDGE 怎么清洗"))
    assert not engine.requests and not result.citations
    assert any(s.status is StepStatus.TIMEOUT for s in result.trace)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "stage", ["get_user_id", "get_report_month", "fill_context_for_report", "fetch_external_data"]
)
async def test_required_failure_stops_at_exact_report_stage(stage, monkeypatch):
    workflow = ReportWorkflow("data/external/records.csv")

    def broken(_):
        raise RuntimeError("private")

    if stage == "fetch_external_data":
        monkeypatch.setattr(workflow._data, "fetch", broken)
    else:
        monkeypatch.setattr("backend.app.agent.report_tools." + stage, broken)
    with pytest.raises(ReportPreparationError) as error:
        await workflow.prepare(subject_id="1001", user_text="2025-01 使用报告")
    assert error.value.stage == stage and "private" not in str(error.value)
    assert all(call.outcome is ToolOutcome.SUCCEEDED for call in error.value.executions[:-1])
    assert error.value.executions[-1].outcome is ToolOutcome.FAILED


@pytest.mark.asyncio
async def test_relative_month_and_implicit_latest_are_account_scoped(tmp_path):
    path = tmp_path / "source.csv"
    path.write_text("user_id,month,count\nu1,2024-07,5\nu2,2025-10,2\n", encoding="utf8")
    workflow = ReportWorkflow(path)
    today = datetime.now(timezone(timedelta(hours=8))).date()
    assert workflow.parse_month("本月使用报告") == today.strftime("%Y-%m")
    assert workflow.parse_month("上个月的月报") == (
        today.replace(day=1) - timedelta(days=1)
    ).strftime("%Y-%m")
    assert (await workflow.prepare(subject_id="u1", user_text="生成月报")).month == "2024-07"
    with pytest.raises(ReportPreparationError, match="invalid_month"):
        await workflow.prepare(subject_id="u1", user_text="2025-13 月报")


@pytest.mark.asyncio
async def test_manual_fallback_answers_each_need_and_only_cites_the_three_sections():
    question = "X9-EDGE 适合养猫吗？平时怎么清洗？续航多久？"
    text = Path("data/型号使用说明/曜石边角版使用说明.md").read_text(encoding="utf8")
    sections = text.split("\n## ")
    selected = tuple(
        manual("X9-EDGE 使用说明 > " + section.splitlines()[0], section)
        for section in (sections[1], sections[5], sections[4])
    )

    class Offline:
        async def retrieve(self, _):
            return RetrievalResult(
                hits=selected, confidence=0.42, degraded_dependencies=("vector_store",)
            )

    engine = FakeReActEngine({})
    result = await AgentRuntime(react_engine=engine, retriever=Offline()).execute(
        AgentRequest("r", "s", "u", "m", question)
    )
    assert result.model_name == "manual-extract-v1"
    assert not engine.requests
    for term in ("养宠家庭", "每次任务后", "没有给出具体的续航时长"):
        assert term in result.public_content
    assert "##" not in result.public_content and "|" not in result.public_content
    assert {c.chunk_id for c in result.citations} == {hit.chunk.chunk_id for hit in selected}


@pytest.mark.parametrize(
    "question",
    [
        "S8-AIR 怎么清洗",
        "X9-EDGE 和 S8-AIR 怎么清洗",
        "X9-EDGE 漏电还能清洗吗",
        "X9-EDGE 清洗和续航多久",
        "X9-EDGE 故障了怎么清洗",
        "X9-EDGE 支持多长时间质保",
    ],
)
def test_manual_extraction_requires_complete_scoped_rows(question):
    from backend.app.agent.customer_skills import manual_reply

    hit = manual("X9-EDGE 使用说明 > 维护建议", "| 每周 | 清理毛发 |")
    assert manual_reply(question, plan_support(question), (hit,), 3) is None


@pytest.mark.asyncio
async def test_vector_timeout_preserves_keyword_results_and_invalidates_on_replace():
    from backend.app.rag.lexical import BM25KeywordIndex
    from backend.app.rag.retrieval import HybridRetriever, LexicalReranker

    class SlowEmbeddings:
        async def embed_query(self, query):
            await asyncio.Event().wait()

    doc = manual("维护建议", "X9-EDGE 定期清理主刷毛发").chunk
    keywords = BM25KeywordIndex((doc,))
    retriever = HybridRetriever(
        SlowEmbeddings(), None, keywords, LexicalReranker(), channel_timeout_seconds=0.02
    )
    result = await retriever.retrieve("X9-EDGE 怎么清理主刷毛发")
    assert result.hits[0].chunk == doc and result.degraded_dependencies == ("vector_store",)
    await keywords.replace_document(doc.document_id, "v2", (replace(doc, content="每周检查轮组"),))
    assert not await keywords.search("主刷毛发", 5)
    assert await keywords.search("检查轮组", 5)
    await keywords.delete_document(doc.document_id)
    assert not await keywords.search("检查轮组", 5)


@pytest.mark.asyncio
async def test_model_deadline_cancels_stalled_generation_and_uses_validated_rows():
    stopped = asyncio.Event()

    class Stalled:
        async def generate(self, *args, **kwargs):
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

    class Retriever:
        async def retrieve(self, _):
            hit = manual("X9-EDGE 使用说明 > 维护建议", "| 每周 | 清理毛发 |")
            return RetrievalResult(hits=(hit,), confidence=0.90)

    result = await AgentRuntime(
        react_engine=Stalled(),
        retriever=Retriever(),
        config=RuntimeConfig(generation_timeout_seconds=0.01),
    ).execute(AgentRequest("r", "s", "u", "m", "X9-EDGE 怎么清洗"))
    assert stopped.is_set()
    assert result.status is RunStatus.COMPLETED and "清理毛发" in result.public_content
    assert len(result.citations) == 1 and "model" in result.degraded_dependencies
    assert any(step.error_code is ErrorCode.MODEL_TIMEOUT for step in result.trace)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("area", "expected"), [("30平", "小户型"), ("160平方米", "大户型"), ("90㎡", "90 平方米")]
)
async def test_area_rewrite_preserves_size(area, expected):
    from backend.app.rag.query_rewrite import DeterministicQueryRewriter

    plan = await DeterministicQueryRewriter().rewrite(f"{area}买哪款")
    assert expected in plan.queries[-1]
    if area != "30平":
        assert "小户型" not in plan.queries[-1]
