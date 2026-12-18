from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from backend.app.adapters.llm.fake import FakeReActEngine
from backend.app.adapters.llm.platform_executor import RuntimeRunExecutor
from backend.app.adapters.mcp.robot_catalog import RecommendedRobot
from backend.app.adapters.memory.platform_runtime import PlatformMemoryRuntime
from backend.app.adapters.memory.repository import MemoryPlatformRepository
from backend.app.agent.contracts import (
    AgentRequest,
    AgentRunResult,
    ErrorCode,
    ReviewReason,
    RunStatus,
    StepStatus,
    StepType,
    TraceStep,
)
from backend.app.agent.report_tools import ReportWorkflow
from backend.app.agent.runtime import AgentRuntime
from backend.app.agent.tooling import CancellationToken
from backend.app.application.ports import RunExecution
from backend.app.application.streaming import RunCoordinator
from backend.app.rag.models import Citation, RetrievalResult


class EmptyRetriever:
    async def retrieve(self, query: str) -> RetrievalResult:
        return RetrievalResult(hits=(), confidence=0.0, strategy="test-empty")


class FixedRuntime:
    def __init__(self, result: AgentRunResult) -> None:
        self.result = result
        self.requests: list[AgentRequest] = []

    async def execute(
        self,
        request: AgentRequest,
        *,
        cancellation: CancellationToken | None = None,
    ) -> AgentRunResult:
        if cancellation is not None:
            cancellation.checkpoint()
        self.requests.append(request)
        return self.result


class StreamingRuntime(FixedRuntime):
    supports_token_streaming = True

    def __init__(self, result: AgentRunResult) -> None:
        super().__init__(result)
        self.release = asyncio.Event()
        self.completed = False

    async def execute(
        self,
        request: AgentRequest,
        *,
        cancellation: CancellationToken | None = None,
        on_token=None,
    ) -> AgentRunResult:
        self.requests.append(request)
        assert on_token is not None
        await on_token("首字")
        await self.release.wait()
        self.completed = True
        return self.result


@pytest.mark.asyncio
async def test_runtime_executor_never_publishes_unvalidated_draft_tokens() -> None:
    _, execution = await _prepared_run()
    runtime = StreamingRuntime(
        AgentRunResult(
            run_id=str(execution.run_id),
            status=RunStatus.COMPLETED,
            public_content="现有资料不足以支持可靠结论。",
            candidate_content=None,
            citations=(),
            trace=_trace(),
            confidence=0.2,
            confidence_threshold=0.65,
        )
    )
    stream = RuntimeRunExecutor(runtime).stream(execution)
    events = []

    async def consume() -> None:
        async for event in stream:
            events.append(event)

    task = asyncio.create_task(consume())
    await asyncio.sleep(0)
    runtime.release.set()
    await task

    deltas = "".join(payload["content"] for event_type, payload in events if event_type == "delta")
    assert deltas == "现有资料不足以支持可靠结论。"
    assert "首字" not in deltas


async def _prepared_run() -> tuple[MemoryPlatformRepository, RunExecution]:
    repository = MemoryPlatformRepository()
    now = datetime.now(UTC)
    async with repository.transaction() as tx:
        session = await tx.create_session("subject-1", "integration", now)
        user, assistant, run = await tx.prepare_chat(
            owner_id="subject-1",
            session_id=session.id,
            content="How should I maintain the filter?",
            original_user_message_id=None,
            session_title=None,
            now=now,
        )
    return repository, RunExecution(
        request_id="request-1234",
        subject_id="subject-1",
        session_id=session.id,
        run_id=run.id,
        user_message_id=user.id,
        assistant_message_id=assistant.id,
        input_content=user.content,
    )


def _trace() -> tuple[TraceStep, ...]:
    now = datetime.now(UTC)
    return (
        TraceStep(
            sequence=1,
            step_type=StepType.RETRIEVAL,
            status=StepStatus.SUCCEEDED,
            started_at=now,
            ended_at=now,
            duration_ms=1,
            summary="retrieval completed",
        ),
    )


def _citation() -> Citation:
    document_id = str(uuid4())
    return Citation(
        citation_id=str(uuid4()),
        document_id=document_id,
        document_version="v1",
        chunk_id=f"{document_id}:v1:0001",
        title="Filter maintenance",
        source="kb://maintenance/filter",
        score=0.95,
        excerpt="Clean the filter regularly.",
    )


@pytest.mark.asyncio
async def test_runtime_result_is_streamed_and_persisted() -> None:
    repository, execution = await _prepared_run()
    runtime = FixedRuntime(
        AgentRunResult(
            run_id=str(execution.run_id),
            status=RunStatus.COMPLETED,
            public_content="Clean the filter regularly.",
            candidate_content=None,
            citations=(_citation(),),
            trace=_trace(),
            confidence=0.91,
            confidence_threshold=0.65,
            model_name="integration-model",
            retrieval_strategy="hybrid-rerank",
        )
    )
    coordinator = RunCoordinator(repository, RuntimeRunExecutor(runtime))

    await coordinator._execute(execution)

    run = repository.runs[execution.run_id]
    message = repository.messages[execution.assistant_message_id]
    events = repository.events[execution.run_id]
    assert run.status == "completed"
    assert run.model == "integration-model"
    assert run.retrieval_strategy == "hybrid-rerank"
    assert run.steps[0]["step_type"] == "retrieval"
    assert run.citations[0]["document_version"] == "v1"
    assert message.content == "Clean the filter regularly."
    assert message.citations == run.citations
    assert events[-1].event["event_type"] == "done"
    assert runtime.requests[0].run_id == str(execution.run_id)


@pytest.mark.asyncio
async def test_done_is_committed_before_post_terminal_summary_work(monkeypatch) -> None:
    repository, execution = await _prepared_run()
    runtime = FixedRuntime(
        AgentRunResult(
            run_id=str(execution.run_id),
            status=RunStatus.COMPLETED,
            public_content="回答已经完成。",
            candidate_content=None,
            citations=(),
            trace=_trace(),
            confidence=0.91,
            confidence_threshold=0.65,
        )
    )
    entered_post_terminal = asyncio.Event()
    release_post_terminal = asyncio.Event()
    original = repository.record_product_recommendations

    async def blocked_record_product_recommendations(**kwargs):
        entered_post_terminal.set()
        await release_post_terminal.wait()
        return await original(**kwargs)

    monkeypatch.setattr(
        repository,
        "record_product_recommendations",
        blocked_record_product_recommendations,
    )
    task = asyncio.create_task(
        RunCoordinator(repository, RuntimeRunExecutor(runtime))._execute(execution)
    )

    await asyncio.wait_for(entered_post_terminal.wait(), timeout=2)
    assert repository.events[execution.run_id][-1].event["event_type"] == "done"
    assert repository.runs[execution.run_id].status == "completed"

    release_post_terminal.set()
    await task


@pytest.mark.asyncio
async def test_runtime_executor_emits_authoritative_answer_after_generation_finishes() -> None:
    _, execution = await _prepared_run()
    runtime = StreamingRuntime(
        AgentRunResult(
            run_id=str(execution.run_id),
            status=RunStatus.COMPLETED,
            public_content="首字完成",
            candidate_content=None,
            citations=(),
            trace=_trace(),
            confidence=0.91,
            confidence_threshold=0.65,
        )
    )
    stream = RuntimeRunExecutor(runtime).stream(execution)

    for _ in range(6):
        event_type, _ = await anext(stream)
        assert event_type == "status"
    runtime.release.set()
    remaining = [event async for event in stream]
    deltas = "".join(payload["content"] for event_type, payload in remaining if event_type == "delta")
    assert deltas == "首字完成"
    assert runtime.completed is True
    assert remaining[-1][0] == "done"


@pytest.mark.asyncio
async def test_runtime_executor_reveals_checked_answer_without_artificial_wait(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, execution = await _prepared_run()
    runtime = StreamingRuntime(
        AgentRunResult(
            run_id=str(execution.run_id),
            status=RunStatus.COMPLETED,
            public_content="首字完成",
            candidate_content=None,
            citations=(),
            trace=_trace(),
            confidence=0.91,
            confidence_threshold=0.65,
        )
    )
    sleep_calls: list[float] = []

    async def record_sleep(seconds: float) -> None:
        sleep_calls.append(seconds)

    monkeypatch.setattr(
        "backend.app.adapters.llm.platform_executor.asyncio.sleep",
        record_sleep,
    )
    stream = RuntimeRunExecutor(runtime).stream(execution)

    for _ in range(6):
        await anext(stream)
    runtime.release.set()
    remaining = [event async for event in stream]
    assert any(event_type == "delta" for event_type, _ in remaining)
    assert remaining[-1][0] == "done"
    assert sleep_calls == []


@pytest.mark.asyncio
async def test_followup_answer_models_always_emit_matching_product_cards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, prepared = await _prepared_run()
    execution = RunExecution(
        request_id=prepared.request_id,
        subject_id=prepared.subject_id,
        session_id=prepared.session_id,
        run_id=prepared.run_id,
        user_message_id=prepared.user_message_id,
        assistant_message_id=prepared.assistant_message_id,
        input_content="其他同类产品呢",
    )
    answer = "供你参考：X9-EDGE 曜石 Edge、S8-LUNA 皓月、X9-OBSIDIAN 曜石。"
    runtime = FixedRuntime(
        AgentRunResult(
            run_id=str(execution.run_id),
            status=RunStatus.COMPLETED,
            public_content=answer,
            candidate_content=None,
            citations=(),
            trace=_trace(),
            confidence=0.91,
            confidence_threshold=0.65,
        )
    )
    catalog = tuple(
        RecommendedRobot(
            product_id=product_id,
            model=model,
            name=name,
            price=price,
            highlights=(),
            recommended_for=(),
            image_key=f"robot-{product_id}",
            score=1.0,
            catalog_source="catalog",
        )
        for product_id, model, name, price in (
            ("x9-edge", "X9-EDGE", "X9 Edge", 3599),
            ("s8-luna", "S8-LUNA", "S8 皓月", 2999),
            ("x9-obsidian", "X9-OBSIDIAN", "X9 曜石", 4299),
        )
    )
    calls: list[tuple[str, int]] = []

    async def fake_recommend(query: str, *, limit: int = 3):
        calls.append((query, limit))
        return catalog

    monkeypatch.setattr(
        "backend.app.adapters.llm.platform_executor.recommend_robots",
        fake_recommend,
    )
    monkeypatch.setattr(
        "backend.app.adapters.llm.platform_executor._ANSWER_REVEAL_DELAY_SECONDS",
        0,
    )

    events = [event async for event in RuntimeRunExecutor(runtime).stream(execution)]
    cards = [
        payload
        for event_type, payload in events
        if event_type == "product_recommendation"
    ]

    assert calls == [(answer, 6)]
    assert [card["product_id"] for card in cards] == [
        "x9-edge",
        "s8-luna",
        "x9-obsidian",
    ]


@pytest.mark.asyncio
async def test_recommendation_colors_do_not_block_terminal_done_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A structured catalog field must not prevent stream finalization."""
    repository, execution = await _prepared_run()
    answer = "S8 皓月适合夜间清洁和婴幼儿家庭。"
    runtime = FixedRuntime(
        AgentRunResult(
            run_id=str(execution.run_id),
            status=RunStatus.COMPLETED,
            public_content=answer,
            candidate_content=None,
            citations=(),
            trace=_trace(),
            confidence=0.91,
            confidence_threshold=0.65,
        )
    )
    catalog = (
        RecommendedRobot(
            product_id="s8-luna",
            model="S8-LUNA",
            name="S8 皓月",
            price=2999,
            highlights=("静音运行",),
            recommended_for=("婴幼儿家庭",),
            image_key="robot-s8-luna",
            score=1.0,
            catalog_source="catalog",
            colors=("月白", "白色"),
        ),
    )

    async def fake_recommend(query: str, *, limit: int = 3):
        return catalog

    monkeypatch.setattr(
        "backend.app.adapters.llm.platform_executor.recommend_robots",
        fake_recommend,
    )
    monkeypatch.setattr(
        "backend.app.adapters.llm.platform_executor._ANSWER_REVEAL_DELAY_SECONDS",
        0,
    )

    await RunCoordinator(repository, RuntimeRunExecutor(runtime))._execute(execution)

    run = repository.runs[execution.run_id]
    events = repository.events[execution.run_id]
    assert run.status == "completed"
    assert events[-1].event["event_type"] == "done"
    recommendation = next(
        event.event
        for event in events
        if event.event["event_type"] == "product_recommendation"
    )
    assert recommendation["payload"]["colors"] == ["月白", "白色"]


@pytest.mark.asyncio
async def test_withheld_candidate_creates_review_without_publication() -> None:
    repository, execution = await _prepared_run()
    review_id = uuid4()
    runtime = FixedRuntime(
        AgentRunResult(
            run_id=str(execution.run_id),
            status=RunStatus.NEEDS_REVIEW,
            public_content="",
            candidate_content="Candidate visible only to reviewers.",
            citations=(_citation(),),
            trace=_trace(),
            confidence=0.42,
            confidence_threshold=0.65,
            review_reasons=(ReviewReason.LOW_CONFIDENCE,),
            model_name="integration-model",
            review_id=str(review_id),
        )
    )
    coordinator = RunCoordinator(repository, RuntimeRunExecutor(runtime))

    await coordinator._execute(execution)

    run = repository.runs[execution.run_id]
    message = repository.messages[execution.assistant_message_id]
    review = repository.reviews[UUID(str(review_id))]
    events = repository.events[execution.run_id]
    review_event = next(
        event.event for event in events if event.event["event_type"] == "review_required"
    )
    assert run.status == "needs_review"
    assert message.status == "needs_review"
    assert message.content == ""
    assert review.candidate_content == "Candidate visible only to reviewers."
    assert review.reason_codes == ["low_confidence"]
    assert review_event["payload"]["review_id"] == str(review_id)


@pytest.mark.asyncio
async def test_report_intent_reaches_runtime_with_bound_subject_and_preflight_data() -> None:
    repository, execution = await _prepared_run()
    report_execution = RunExecution(
        request_id=execution.request_id,
        subject_id="1001",
        session_id=execution.session_id,
        run_id=execution.run_id,
        user_message_id=execution.user_message_id,
        assistant_message_id=execution.assistant_message_id,
        input_content="Generate my 2025-01 usage report",
    )
    runtime = FixedRuntime(
        AgentRunResult(
            run_id=str(execution.run_id),
            status=RunStatus.COMPLETED,
            public_content="report complete",
            candidate_content=None,
            citations=(),
            trace=_trace(),
            confidence=0.95,
            confidence_threshold=0.65,
        )
    )
    executor = RuntimeRunExecutor(
        runtime,
        report_workflow=ReportWorkflow("data/external/records.csv"),
    )

    events = [event async for event in executor.stream(report_execution)]

    request = runtime.requests[0]
    assert request.mode.value == "report"
    assert request.report_scope is not None
    assert request.report_scope.subject_id == "1001"
    assert request.report_scope.start_at.strftime("%Y-%m") == "2025-01"
    assert request.report_context is not None
    assert "用户ID: 1001" in request.report_context
    assert [item.tool_name for item in request.report_tool_executions] == [
        "get_user_id",
        "get_report_month",
        "fill_context_for_report",
        "fetch_external_data",
    ]
    assert events[-1][0] == "done"


@pytest.mark.asyncio
async def test_durable_user_memory_is_recalled_across_sessions_for_same_owner() -> None:
    repository = MemoryPlatformRepository()
    memory = PlatformMemoryRuntime(repository)
    runtime = AgentRuntime(
        react_engine=FakeReActEngine(), retriever=EmptyRetriever(), memory=memory
    )
    now = datetime.now(UTC)
    async with repository.transaction() as tx:
        introduction_session = await tx.create_session("subject-1", "intro", now)
        introduction, _, _ = await tx.prepare_chat(
            owner_id="subject-1",
            session_id=introduction_session.id,
            content="我叫小晚，请记住",
            original_user_message_id=None,
            session_title=None,
            now=now,
        )

    await runtime.execute(
        AgentRequest(
            request_id="request-intro",
            session_id=str(introduction_session.id),
            subject_id="subject-1",
            user_message_id=str(introduction.id),
            user_text=introduction.content,
        )
    )

    async with repository.transaction() as tx:
        recall_session = await tx.create_session("subject-1", "recall", now)
        recall, _, _ = await tx.prepare_chat(
            owner_id="subject-1",
            session_id=recall_session.id,
            content="我叫什么名字？",
            original_user_message_id=None,
            session_title=None,
            now=now,
        )
    result = await runtime.execute(
        AgentRequest(
            request_id="request-recall",
            session_id=str(recall_session.id),
            subject_id="subject-1",
            user_message_id=str(recall.id),
            user_text=recall.content,
        )
    )

    assert result.status is RunStatus.COMPLETED
    assert "小晚" in result.public_content
    assert result.retrieval_strategy == "memory-context"
    stored = [item for item in repository.memories.values() if item.owner_id == "subject-1"]
    assert [(item.memory_type, item.content, item.status) for item in stored] == [
        ("user_fact", "我的名字是小晚", "active")
    ]


@pytest.mark.asyncio
async def test_recent_conversation_is_recalled_from_persisted_session_messages() -> None:
    repository = MemoryPlatformRepository()
    now = datetime.now(UTC)
    async with repository.transaction() as tx:
        session = await tx.create_session("subject-1", "recall", now)
        _, assistant, _ = await tx.prepare_chat(
            owner_id="subject-1",
            session_id=session.id,
            content="我家的地板主要是木地板",
            original_user_message_id=None,
            session_title=None,
            now=now,
        )
        assistant.content = "可以优先选择控水稳定的型号。"
        assistant.status = "completed"
        current, _, _ = await tx.prepare_chat(
            owner_id="subject-1",
            session_id=session.id,
            content="刚才我们说了什么？",
            original_user_message_id=None,
            session_title=None,
            now=now + timedelta(seconds=1),
        )

    result = await AgentRuntime(
        react_engine=FakeReActEngine(),
        retriever=EmptyRetriever(),
        memory=PlatformMemoryRuntime(repository),
    ).execute(
        AgentRequest(
            request_id="request-recall",
            session_id=str(session.id),
            subject_id="subject-1",
            user_message_id=str(current.id),
            user_text=current.content,
        )
    )

    assert result.status is RunStatus.COMPLETED
    assert "木地板" in result.public_content
    assert "控水稳定" in result.public_content
    assert "刚才我们说了什么" not in result.public_content
    assert result.retrieval_strategy == "memory-context"

@pytest.mark.asyncio
@pytest.mark.parametrize(("question", "stage", "message"), [
    ("2025-13 月报", "get_report_month", "月份格式"),
    ("2025-01 月报", "fetch_external_data", "没有使用记录"),
])
async def test_report_failure_persists_stage_and_releases_token(question, stage, message):
    repository, prepared = await _prepared_run()
    execution = replace(prepared, input_content=question)
    executor = RuntimeRunExecutor(
        AgentRuntime(react_engine=FakeReActEngine(), retriever=EmptyRetriever()),
        report_workflow=ReportWorkflow("data/external/records.csv"),
    )
    await RunCoordinator(repository, executor)._execute(execution)
    run = repository.runs[execution.run_id]
    payload = repository.events[execution.run_id][-1].event["payload"]
    assert run.status == "failed" and run.steps[-1]["status"] == "failed"
    assert stage in run.steps[-1]["summary"] and message in payload["message"]
    assert not payload["retryable"]
    assert execution.run_id not in executor._tokens and not executor._outcomes


@pytest.mark.asyncio
async def test_catalog_outage_falls_back_once_without_wrong_product_cards(monkeypatch):
    _, prepared = await _prepared_run()
    execution = replace(prepared, input_content="帮我推荐一款扫地机器人")
    calls = []

    async def broken(query, *, limit):
        calls.append(query)
        raise OSError("private")

    monkeypatch.setattr("backend.app.adapters.llm.platform_executor.recommend_robots", broken)
    monkeypatch.setattr("backend.app.adapters.llm.platform_executor._ANSWER_REVEAL_DELAY_SECONDS", 0)
    result = AgentRunResult(str(execution.run_id), RunStatus.COMPLETED, "X9-EDGE 适合养宠家庭。",
                            None, (), _trace(), 0.9, 0.65)
    executor = RuntimeRunExecutor(FixedRuntime(result))
    events = [event async for event in executor.stream(execution)]
    outcome = await executor.get_outcome(execution.run_id)
    assert calls == [execution.input_content]
    assert events[-1][0] == "done" and not any(t == "product_recommendation" for t, _ in events)
    assert outcome.degraded_dependencies == ("robot_catalog_recommend",)
    assert outcome.trace[0].status is StepStatus.FAILED
    assert [step.sequence for step in outcome.trace] == [1,2]


@pytest.mark.asyncio
async def test_model_timeout_preserves_diagnostics_without_public_draft():
    repository, execution = await _prepared_run()
    failed = replace(_trace()[0], step_type=StepType.GENERATION, status=StepStatus.TIMEOUT,
                     error_code=ErrorCode.MODEL_TIMEOUT)
    result = AgentRunResult(str(execution.run_id), RunStatus.FAILED, "", "private",
                            (), (failed,), 0, 0.65, error_code=ErrorCode.MODEL_TIMEOUT)
    executor = RuntimeRunExecutor(FixedRuntime(result))
    await RunCoordinator(repository, executor)._execute(execution)
    run = repository.runs[execution.run_id]
    payload = repository.events[execution.run_id][-1].event["payload"]
    assert run.steps[0]["error_code"] == "MODEL_TIMEOUT"
    assert payload["retryable"] and "超时" in payload["message"]
    assert "private" not in str(payload) and not executor._outcomes


@pytest.mark.asyncio
async def test_cancel_during_identity_lookup_terminates_without_model_call():
    _, prepared = await _prepared_run()
    entered = asyncio.Event()

    async def resolve(_):
        entered.set()
        await asyncio.Event().wait()

    engine = FakeReActEngine()
    executor = RuntimeRunExecutor(
        AgentRuntime(react_engine=engine, retriever=EmptyRetriever()),
        report_workflow=ReportWorkflow("data/external/records.csv", resolve),
    )
    execution = replace(prepared, input_content="请生成本月月报")

    async def consume():
        return [event async for event in executor.stream(execution)]

    task = asyncio.create_task(consume())
    await asyncio.wait_for(entered.wait(), 1)
    await executor.request_cancel(execution.run_id)
    events = await asyncio.wait_for(task, 1)
    assert events[-1][0] == "done" and events[-1][1]["outcome"] == "cancelled"
    assert not engine.requests and not executor._tokens and not executor._outcomes
