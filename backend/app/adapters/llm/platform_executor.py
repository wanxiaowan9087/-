from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass, is_dataclass, replace
from datetime import UTC, date, datetime
from enum import Enum
from time import monotonic
from typing import Any, Protocol, cast
from uuid import UUID

from backend.app.adapters.mcp.robot_catalog import (
    RecommendedRobot,
    RobotCatalogMcpError,
    recommend_robots,
)
from backend.app.agent.contracts import (
    AgentRequest,
    AgentRunResult,
    CatalogProduct,
    ConversationMode,
    ErrorCode,
    ReportScope,
    RunStatus,
    StepStatus,
    StepType,
    ToolOutcome,
    ToolResult,
)
from backend.app.agent.household import household_selection, is_budget_change, shopping_budget_max
from backend.app.agent.report_tools import ReportPreparationError
from backend.app.agent.runtime import compared_catalog_series, is_catalog_inventory_intent
from backend.app.agent.tooling import (
    CancellationToken,
    RetryPolicy,
    ToolDefinition,
    ToolExecutor,
    ToolRegistry,
)
from backend.app.agent.tracing import TraceRecorder
from backend.app.application.ports import RunExecution
from backend.app.rag.models import DocumentRecord
from backend.app.rag.retrieval_planning import _requested_models

_ANSWER_REVEAL_DELAY_SECONDS = 0.0
logger = logging.getLogger(__name__)


def _jsonable(value: Any) -> Any:
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value):
        return {key: _jsonable(item) for key, item in asdict(cast(Any, value)).items()}
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, tuple | list):
        return [_jsonable(item) for item in value]
    return value


class AgentRuntimePort(Protocol):
    async def execute(
        self,
        request: AgentRequest,
        *,
        cancellation: CancellationToken | None = None,
    ) -> AgentRunResult: ...


class AsyncCloseable(Protocol):
    async def aclose(self) -> None: ...


@dataclass(frozen=True)
class CatalogQuery:
    query: str
    budget_max: int | None = None


async def _catalog_query(arguments: CatalogQuery) -> ToolResult:
    budget_max = arguments.budget_max
    try:
        if budget_max is None:
            items = await recommend_robots(arguments.query, limit=6)
        else:
            items = await recommend_robots(arguments.query, limit=6, budget_max=budget_max)
    except RobotCatalogMcpError as exc:
        if isinstance(exc.__cause__, TimeoutError):
            raise TimeoutError from exc
        raise
    if not items and budget_max is None:
        raise RobotCatalogMcpError("empty catalog")
    return ToolResult("catalog loaded", internal_content=items)


_CATALOG = ToolExecutor(
    ToolRegistry(
        (
            ToolDefinition(
                name="robot_catalog_recommend",
                purpose="读取本地商品目录",
                input_type=CatalogQuery,
                handler=_catalog_query,
                timeout_seconds=3.5,
                retry_policy=RetryPolicy(max_attempts=1),
            ),
        )
    )
)


async def _discard_draft(_: str) -> None:
    # Never publish, duplicate or queue text before the release check.
    return None


def _error_payload(code: ErrorCode, reason: str = "") -> dict[str, Any]:
    guidance = {
        "missing_mapping": "当前账号还没有关联设备记录，请确认绑定后再生成月报。",
        "invalid_month": "月份格式不正确，请按 2025-01 这样的格式提供年月。",
        "no_records": "当前账号在所查时段没有使用记录，可以换一个有记录的月份。",
    }
    message = guidance.get(reason) or {
        ErrorCode.TOOL_TIMEOUT: "读取数据超时，请稍后重试。",
        ErrorCode.TOOL_FAILED: "暂时无法读取月报数据，请稍后再试。",
        ErrorCode.MODEL_TIMEOUT: "回答生成超时，请稍后重试。",
        ErrorCode.MODEL_UNAVAILABLE: "回答服务暂时不可用，请稍后重试。",
    }.get(code, "这次回答未能完成，请稍后再试。")
    retryable = code in {ErrorCode.MODEL_TIMEOUT, ErrorCode.TOOL_TIMEOUT}
    return {
        "code": code.value,
        "message": message,
        "retryable": retryable,
        "retry_after_seconds": None,
    }


class RuntimeRunExecutor:
    """Adapts the AI runtime result to the platform's durable event seam."""

    def __init__(
        self,
        runtime: AgentRuntimePort,
        *,
        report_workflow: Any | None = None,
        owned_async_resources: Sequence[AsyncCloseable] = (),
    ) -> None:
        self._runtime = runtime
        self._report_workflow = report_workflow
        self.knowledge_indexer: Any | None = None
        self.vector_probe: Any | None = None
        self.initialize_knowledge_index: Callable[[], Awaitable[None]] | None = None
        self.robot_catalog_document: DocumentRecord | None = None
        self.robot_catalog_recommend: (
            Callable[..., Awaitable[tuple[RecommendedRobot, ...]]] | None
        ) = None
        self._tokens: dict[UUID, CancellationToken] = {}
        self._outcomes: dict[UUID, Any] = {}
        self._lock = asyncio.Lock()
        self._owned_async_resources = tuple(owned_async_resources)

    async def stream(self, execution: RunExecution) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        stream_started = monotonic()
        token = CancellationToken()
        async with self._lock:
            self._tokens[execution.run_id] = token
        try:
            async for event in self._run(execution, token, stream_started):
                yield event
        except asyncio.CancelledError:
            if not token.cancelled:
                raise
            yield (
                "done",
                {
                    "outcome": "cancelled",
                    "assistant_message_id": None,
                    "finish_reason": "user_cancelled",
                    "usage": None,
                },
            )
        finally:
            async with self._lock:
                self._tokens.pop(execution.run_id, None)

    async def _run(
        self, execution: RunExecution, token: CancellationToken, stream_started: float
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        report = None
        recommendations: tuple[RecommendedRobot, ...] = ()
        catalog_products: tuple[CatalogProduct, ...] = ()
        preflight = TraceRecorder()
        catalog_failed = False
        catalog_checked = False
        budget_max = shopping_budget_max(execution.input_content)

        async def lookup(query: str, trace: TraceRecorder) -> tuple[RecommendedRobot, ...]:
            nonlocal catalog_failed
            call = await _CATALOG.execute(
                "robot_catalog_recommend",
                {"query": query, "budget_max": budget_max},
                cancellation=token,
            )
            trace.record_tool(call)
            token.checkpoint()
            catalog_failed = call.outcome is not ToolOutcome.SUCCEEDED
            return () if catalog_failed else call.internal_content

        yield "status", {"phase": "accepted", "detail": None}
        token.checkpoint()
        yield "status", {"phase": "preparing_context", "detail": None}
        if self._report_workflow is not None and self._report_workflow.is_report_intent(
            execution.input_content
        ):
            try:
                report = await self._report_workflow.prepare(
                    subject_id=execution.subject_id,
                    user_text=execution.input_content,
                    cancellation=token,
                )
                start_at, end_at = _month_bounds(report.month)
            except Exception as exc:
                code = ErrorCode.TOOL_FAILED
                reason = "unavailable"
                if isinstance(exc, ReportPreparationError):
                    for call in exc.executions:
                        preflight.record_tool(call)
                    code = exc.executions[-1].error_code or code
                    reason = exc.reason
                else:
                    step = preflight.start(StepType.TOOL, "report_preparation")
                    preflight.finish(step, StepStatus.FAILED, "tool=report_preparation", code)
                logger.warning(
                    "report preflight failed",
                    extra={
                        "run_id": str(execution.run_id),
                        "tool_name": getattr(exc, "stage", "report_preparation"),
                        "error_code": code.value,
                        "reason": reason,
                    },
                )
                self._outcomes[execution.run_id] = AgentRunResult(
                    run_id=str(execution.run_id),
                    status=RunStatus.FAILED,
                    public_content="",
                    candidate_content=None,
                    citations=(),
                    trace=preflight.snapshot(),
                    confidence=0,
                    confidence_threshold=0,
                    error_code=code,
                    model_name="report-preflight",
                    retrieval_strategy="report-preflight",
                )
                yield "error", _error_payload(code, reason)
                return
        elif _is_robot_recommendation_intent(execution.input_content):
            recommendations = await lookup(execution.input_content, preflight)
            catalog_checked = not catalog_failed
            catalog_products = tuple(
                CatalogProduct(
                    product_id=item.product_id,
                    model=item.model,
                    name=item.name,
                    price=item.price,
                    highlights=item.highlights,
                    recommended_for=item.recommended_for,
                    colors=item.colors,
                )
                for item in recommendations
            )
        request = AgentRequest(
            request_id=execution.request_id,
            session_id=str(execution.session_id),
            subject_id=execution.subject_id,
            user_message_id=str(execution.user_message_id),
            user_text=execution.input_content,
            run_id=str(execution.run_id),
            mode=(ConversationMode.REPORT if report is not None else ConversationMode.CHAT),
            report_scope=(
                ReportScope(execution.subject_id, start_at, end_at) if report is not None else None
            ),
            report_context=report.context if report is not None else None,
            report_tool_executions=report.tool_executions if report is not None else (),
            catalog_products=catalog_products,
            catalog_checked=catalog_checked,
        )
        for phase in ("retrieving", "reasoning", "generating", "checking_policy"):
            token.checkpoint()
            yield "status", {"phase": phase, "detail": None}
        if bool(getattr(self._runtime, "supports_token_streaming", False)):
            result = await cast(Any, self._runtime).execute(
                request, cancellation=token, on_token=_discard_draft
            )
        else:
            result = await self._runtime.execute(request, cancellation=token)
        token.checkpoint()
        logger.info(
            "agent generation completed; finalizing stream",
            extra={
                "component": "agent-runtime",
                "run_id": str(execution.run_id),
                "duration_ms": round((monotonic() - stream_started) * 1000),
                "status": result.status.value,
                "content_chars": len(result.public_content),
            },
        )
        postflight = TraceRecorder()
        publish_cards = (
            result.status is RunStatus.COMPLETED
            and (result.confidence >= result.confidence_threshold or bool(result.citations))
            and not result.review_reasons
        )
        if (
            publish_cards
            and not recommendations
            and not catalog_failed
            and budget_max is None
            and _requested_models(result.public_content)
        ):
            recommendations = await lookup(result.public_content, postflight)
        selected_recommendations = (
            _filter_recommendations(recommendations, result.public_content, budget_max=budget_max)
            if publish_cards else ()
        )
        if preflight.snapshot() or postflight.snapshot():
            steps = (*preflight.snapshot(), *result.trace, *postflight.snapshot())
            result = replace(
                result,
                trace=tuple(replace(step, sequence=i) for i, step in enumerate(steps, start=1)),
                degraded_dependencies=(*result.degraded_dependencies, "robot_catalog_recommend")
                if catalog_failed
                else result.degraded_dependencies,
            )
        for recommendation in selected_recommendations:
            yield "product_recommendation", _jsonable(recommendation)
        async with self._lock:
            self._outcomes[execution.run_id] = result
        for citation in result.citations:
            yield "citation", _jsonable(citation)
        logger.info(
            "agent stream post-processing completed",
            extra={
                "component": "stream-finalization",
                "run_id": str(execution.run_id),
                "duration_ms": round((monotonic() - stream_started) * 1000),
                "citation_count": len(result.citations),
                "recommendation_count": len(selected_recommendations),
            },
        )
        if result.status is RunStatus.NEEDS_REVIEW:
            yield (
                "review_required",
                {
                    "review_id": result.review_id,
                    "reason_codes": [reason.value for reason in result.review_reasons],
                    "confidence": result.confidence,
                    "draft_withheld": True,
                },
            )
            yield (
                "done",
                {
                    "outcome": "needs_review",
                    "assistant_message_id": None,
                    "finish_reason": "needs_review",
                    "usage": None,
                },
            )
            logger.info(
                "agent stream terminal event emitted",
                extra={
                    "component": "stream-finalization",
                    "run_id": str(execution.run_id),
                    "duration_ms": round((monotonic() - stream_started) * 1000),
                    "outcome": "needs_review",
                },
            )
        elif result.status is RunStatus.COMPLETED:
            chunks = _chunks(result.public_content)
            if chunks and _ANSWER_REVEAL_DELAY_SECONDS > 0:
                await asyncio.sleep(_ANSWER_REVEAL_DELAY_SECONDS)
            token.checkpoint()
            for index, content in enumerate(chunks):
                token.checkpoint()
                yield "delta", {"index": index, "content": content}
            yield (
                "done",
                {
                    "outcome": "completed",
                    "assistant_message_id": str(execution.assistant_message_id),
                    "finish_reason": "stop",
                    "usage": None,
                },
            )
            logger.info(
                "agent stream terminal event emitted",
                extra={
                    "component": "stream-finalization",
                    "run_id": str(execution.run_id),
                    "duration_ms": round((monotonic() - stream_started) * 1000),
                    "outcome": "completed",
                },
            )
        elif result.status is RunStatus.CANCELLED:
            yield (
                "done",
                {
                    "outcome": "cancelled",
                    "assistant_message_id": None,
                    "finish_reason": "user_cancelled",
                    "usage": None,
                },
            )
        else:
            yield "error", _error_payload(result.error_code or ErrorCode.INTERNAL_ERROR)

    async def request_cancel(self, run_id: UUID) -> None:
        async with self._lock:
            token = self._tokens.get(run_id)
        if token is not None:
            token.cancel()

    async def get_outcome(self, run_id: UUID) -> Any | None:
        async with self._lock:
            return self._outcomes.pop(run_id, None)

    async def health(self) -> str:
        return "available"

    async def close(self) -> None:
        async with self._lock:
            for token in self._tokens.values():
                token.cancel()
            self._tokens.clear()
            self._outcomes.clear()
        for resource in self._owned_async_resources:
            await resource.aclose()


def _chunks(content: str, *, size: int = 12) -> list[str]:
    """Emit small transport chunks; the browser animates them character-by-character."""
    if size < 1:
        raise ValueError("chunk size must be positive")
    return [content[index : index + size] for index in range(0, len(content), size)]


def _filter_recommendations(
    recommendations: tuple[RecommendedRobot, ...], answer: str, *, budget_max: int | None = None
) -> tuple[RecommendedRobot, ...]:
    models = set(_requested_models(answer))
    return tuple(
        item for item in recommendations
        if item.model.upper() in models and (budget_max is None or 0 < item.price <= budget_max)
    )


def _month_bounds(month: str) -> tuple[datetime, datetime]:
    year, number = (int(value) for value in month.split("-", 1))
    start = datetime(year, number, 1, tzinfo=UTC)
    end = (
        datetime(year + 1, 1, 1, tzinfo=UTC)
        if number == 12
        else datetime(year, number + 1, 1, tzinfo=UTC)
    )
    return start, end


def _is_robot_recommendation_intent(text: str) -> bool:
    if compared_catalog_series(text) or household_selection(text) or is_budget_change(text):
        return True
    compact = re.sub(r"\s+", "", text).casefold()
    robot_subject = any(
        term in compact for term in ("机器人", "扫地机", "扫拖机", "扫拖机器人", "型号", "机型")
    )
    # Product-selection questions are often phrased without the word
    # “机器人” (for example, “我家最适合哪一款”).  Keep this list narrow so
    # unrelated requests such as “推荐一部电影” still use the normal route.
    recommendation_request = any(
        term in compact
        for term in (
            "推荐",
            "建议买",
            "选购",
            "买什么",
            "买哪款",
            "哪个型号",
            "什么型号",
            "适合我",
            "最适合",
            "哪一款",
            "哪款",
            "哪一个",
            "哪个更适合",
            "应该选",
            "帮我选",
            "适合什么家庭",
        )
    )
    product_catalog_request = "产品" in compact and any(
        term in compact for term in ("介绍", "现有", "有哪些", "目录", "清单", "型号")
    )
    # A known model name makes an otherwise short suitability question
    # unambiguous (e.g. “S8 皓月适合什么家庭”).
    known_model = bool(_requested_models(text))
    color_followup = any(
        color in compact
        for color in (
            "白色",
            "白的",
            "黑色",
            "黑的",
            "灰色",
            "灰的",
            "月白",
            "云白",
            "曜石黑",
            "岩灰",
        )
    ) and any(marker in compact for marker in ("喜欢", "偏好", "想要", "想选", "颜色"))
    inventory_request = is_catalog_inventory_intent(compact)
    explicit_product_request = "产品" in compact and recommendation_request
    return (
        (robot_subject and recommendation_request)
        or explicit_product_request
        or product_catalog_request
        or (known_model and recommendation_request)
        or (
            not robot_subject
            and recommendation_request
            and any(
                marker in compact for marker in ("适合", "选择", "选一", "哪一", "哪款", "哪一个")
            )
        )
        or color_followup
        or inventory_request
    )
