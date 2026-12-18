"""Explicit LangGraph routing for memory-first, grounded answers.

The graph is intentionally small: it owns the decision about *where* an
answer may come from, while ``AgentRuntime`` continues to own policy,
generation, tracing and persistence.  Keeping those responsibilities apart
prevents a second agent implementation from drifting from the application
service.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable
from time import monotonic
from typing import Any, Literal, TypedDict, cast

from ..rag.models import RetrievalResult
from ..rag.retrieval_planning import _requested_models, exact_model, is_collection_query
from .contracts import ConversationMessage, MemoryContext
from .customer_skills import pet_fit_followup
from .profile import remembered_device

MemoryAnswer = Callable[[str, MemoryContext], str | None]
MemoryFallback = Callable[[str, MemoryContext], Awaitable[str | None]]
Retriever = Callable[[str], Awaitable[RetrievalResult]]
EvidencePolisher = Callable[[str, RetrievalResult], Awaitable[str]]
RouteName = Literal["memory", "knowledge", "insufficient"]
logger = logging.getLogger(__name__)
_POLISH_SKIP_CONFIDENCE = 0.92


_CONTEXTUAL_SEASON_RE = re.compile(r"(春季|夏季|秋季|冬季)")
_DOMAIN_MARKERS = (
    "机器人",
    "扫地",
    "扫拖",
    "保养",
    "维护",
    "清洁",
    "滤网",
    "电池",
    "拖布",
    "型号",
    "产品",
)
_PRODUCT_FOLLOWUP = re.compile(
    r"^(?:(?:那|那么|还有|再|具体|请问|请|麻烦)[，,\s]*)?"
    r"(?:怎么|如何|怎样|能否|能不能|能|可以|是否|有没有|需要|要不要|有什么|"
    r"多久|多长|多少钱|价格|售价|续航|"
    r"清洗|清理|清洁|保养|维护|滤网|尘盒|主刷|边刷|滚刷|刷子|拖布|电池|充电|水箱|"
    r"耗材|配件|噪音|吸力|保修|质保|安装|建图|功能|特点|介绍)"
)
_SINGULAR_REFERENCE = re.compile(r"这[台款种]|那[台款种]|它(?!们)|该(?:机型|型号|产品)")
_REFERENCE_OPINION = re.compile(
    r"^(?:那|请问)?(?:这[台款]|那[台款]|它|该(?:机型|型号|产品))"
    r"(?:怎么样|怎样|如何|好不好|值不值得买|值得买吗)[呢啊呀]?[。？！!?]*$"
)
_REFERENCE_PROMPT_PREFIX = "刚才提到了"
_REFERENCE_PROMPT_SUFFIX = "。你指的是哪一款？"
_OTHER_TOPIC = re.compile(
    r"换个话题|先不聊|不聊这个|别聊|^(?:手机|汽车|空调|衣服|电脑|冰箱)|"
    r"(?:清洗|清洁|维修)(?:手机|汽车|空调|衣服|电脑|冰箱)"
)


def _is_product_followup(text: str) -> bool:
    compact = re.sub(r"\s+", "", text)
    return bool(
        len(compact) <= 64
        and not _OTHER_TOPIC.search(compact)
        and (_PRODUCT_FOLLOWUP.search(compact) or _SINGULAR_REFERENCE.search(compact))
    )


def _conversation_models(
    messages: list[ConversationMessage], *, include_comparisons: bool = False
) -> tuple[str, ...]:
    """Prefer user-selected products, then a single recent recommendation.

    Stop at an unrelated user turn. Neither durable device facts nor a stale
    summary should override the product selected in this conversation.
    """
    assistant_models: tuple[str, ...] = ()
    multiple: tuple[str, ...] = ()
    for message in reversed(messages):
        if message.role == "assistant":
            if not assistant_models:
                assistant_models = _requested_models(message.content)
            continue
        if message.role != "user" or not message.content.strip():
            continue
        models = _requested_models(message.content)
        if models:
            return models
        series_turn = bool(re.match(r"^(?:请问)?(?:X9|S8|M6)(?![A-Z0-9_-])", message.content.strip(), re.I))
        product_turn = (include_comparisons and series_turn) or _is_product_followup(message.content) or any(
            marker in message.content for marker in (*_DOMAIN_MARKERS, "推荐", "选购")
        )
        if not product_turn or _OTHER_TOPIC.search(message.content):
            return multiple
        if len(assistant_models) == 1 and not multiple:
            return assistant_models
        if include_comparisons and len(assistant_models) > 1 and not multiple:
            multiple = assistant_models
        assistant_models = ()
    return multiple or (assistant_models if len(assistant_models) == 1 else ())


_SERIES_VARIANTS = {
    "X9": ("X9-EDGE", "X9-OBSIDIAN"),
    "M6": ("M6-MINI", "M6-TERRA"),
    "S8": ("S8-AIR", "S8-LUNA"),
}
_SIMPLE_CARE = re.compile(
    r"(?:请问|请教|请|一下|到了|现在|冬天|冬季|春天|春季|夏天|夏季|秋天|秋季|"
    r"怎么|怎样|如何|该|需要|平时|日常|做|保养|清理|清洗|维护|扫地机器人|机器人|"
    r"系列|这款|这台|的|了|呢|啊|呀|下|[，,。？！!? \s])+"
)


def _care_series(query: str) -> str | None:
    """Only clarify simple care requests, never intercept faults or mixed questions."""
    series = re.findall(r"X9|M6|S8", query.upper())
    if len(series) != 1 or not re.search(r"保养|清理|清洗|维护", query):
        return None
    rest = query.upper().replace(series[0], "")
    return series[0] if _SIMPLE_CARE.fullmatch(rest) else None


def is_specific_seasonal_care(query: str) -> bool:
    models = _requested_models(query)
    if len(models) != 1 or not re.search(r"[春夏秋冬][天季]", query):
        return False
    series, variant = models[0].split("-")
    short = re.sub(rf"{series}[-_ ]*{variant}", series, query, flags=re.I)
    return _care_series(short) == series


def _care_prompt(series: str) -> str:
    first, second = _SERIES_VARIANTS[series]
    return (
        f"你用的是 {first} 还是 {second}？这两款的保养重点不同。"
        "可以看机身标签上的型号，回复型号就行。"
    )


def _resume_care(current: str, messages: list[ConversationMessage]) -> str | None:
    if len(messages) < 2 or messages[-1].role != "assistant" or messages[-2].role != "user":
        return None
    previous = messages[-2].content.strip()
    series = _care_series(previous)
    if not series or messages[-1].content.strip() != _care_prompt(series):
        return None
    choice = re.sub(r"[\s_-]", "", current).upper().rstrip("。！!")
    for model in _SERIES_VARIANTS[series]:
        if choice in (model.replace("-", ""), model.split("-")[1]):
            return re.sub(series, model, previous, flags=re.I)[:240]
    return None


def short_model_overview(text: str) -> str | None:
    body = re.sub(r"[呢吗么呀啊。？！!?\s]+$", "", text.strip())
    return exact_model(body) if body else None


def contextualize_retrieval_query(
    user_text: str, memory_context: MemoryContext
) -> str:
    """Carry bounded conversation focus into retrieval without old instructions."""
    current = re.sub(r"\s+", " ", user_text).strip()
    if not current:
        return current

    compact = re.sub(r"\s+", "", current)
    messages = list(memory_context.window)
    # The current user turn is persisted before building context. Remove only
    # that last occurrence, not earlier identical follow-ups in the window.
    if messages and messages[-1].role == "user" and re.sub(
        r"\s+", "", messages[-1].content
    ) == compact:
        messages.pop()
    resumed = _resume_care(current, messages)
    if resumed:
        return resumed
    if len(messages) >= 2 and messages[-1].role == "assistant" and messages[-2].role == "user":
        prior_question, clarification = messages[-2].content, messages[-1].content
        selected = exact_model(current.strip(" 。！？!?"))
        if (
            selected
            and clarification.startswith(_REFERENCE_PROMPT_PREFIX)
            and clarification.endswith(_REFERENCE_PROMPT_SUFFIX)
            and selected in _requested_models(clarification)
            and _is_product_followup(prior_question)
            and _SINGULAR_REFERENCE.search(prior_question)
        ):
            return f"{selected} {prior_question}"[:240]
    if model := short_model_overview(current):
        return f"{model} 使用说明 型号定位 介绍"
    if _requested_models(current) or is_collection_query(current) or _OTHER_TOPIC.search(current):
        return current
    if series := _care_series(current):
        prior = _conversation_models(messages)
        if len(prior) == 1 and prior[0] in _SERIES_VARIANTS[series]:
            return re.sub(series, prior[0], current, flags=re.I)[:240]
        return current
    # An explicit but unresolved series must not inherit a different product.
    if re.search(r"(?:X9|S8|M6)(?![0-9])", current, re.I):
        return current
    # Only the explicit possessive points at a saved device. Ordinary pronouns
    # still refer to the current conversation, even after a product comparison.
    if re.search(r"我的设备|我家?的扫地机器人", compact):
        device = remembered_device(memory_context)
        if device and (model := exact_model(device)):
            return f"{model} {current}"[:240]
    if _is_product_followup(current) or pet_fit_followup(current):
        models = _conversation_models(
            messages, include_comparisons=bool(_SINGULAR_REFERENCE.search(current))
        )
        if models:
            return f"{' '.join(models)} {current}"[:240]

    has_season = bool(_CONTEXTUAL_SEASON_RE.search(compact))
    lacks_subject = not any(marker in compact for marker in _DOMAIN_MARKERS)
    if not (has_season and lacks_subject):
        return current

    previous_user = next(
        (
            message
            for message in reversed(messages)
            if message.role == "user"
            and message.content.strip()
        ),
        None,
    )
    if previous_user is None:
        return current
    if not any(marker in previous_user.content for marker in _DOMAIN_MARKERS):
        return current

    subject = _CONTEXTUAL_SEASON_RE.sub("", previous_user.content)
    subject = re.sub(r"\s+", " ", subject).strip(" ，,。！？!?；;")
    if not subject:
        return current
    return f"{subject} {current}"[:240]


class RouteState(TypedDict, total=False):
    user_text: str
    memory_context: MemoryContext
    memory_answer: str | None
    retrieval: RetrievalResult | None
    polished_context: str | None
    route: RouteName
    retrieval_query: str


class MemoryKnowledgeRoute:
    """Compile and invoke the memory -> knowledge -> evidence graph."""

    def __init__(
        self,
        *,
        answer_memory: MemoryAnswer,
        memory_fallback: MemoryFallback | None = None,
        retrieve: Retriever,
        polish: EvidencePolisher | None = None,
    ) -> None:
        self._answer_memory = answer_memory
        self._memory_fallback = memory_fallback
        self._retrieve = retrieve
        self._polish = polish

    async def _try_polish(
        self, user_text: str, retrieval: RetrievalResult
    ) -> str | None:
        if self._polish is None:
            return None
        if retrieval.confidence >= _POLISH_SKIP_CONFIDENCE:
            logger.info(
                "evidence polish skipped for high-confidence retrieval",
                extra={
                    "component": "evidence-polisher",
                    "confidence": round(retrieval.confidence, 3),
                },
            )
            return None
        started = monotonic()
        try:
            polished = (await self._polish(user_text, retrieval)).strip()
        except Exception:
            logger.warning(
                "evidence polish degraded; retaining raw retrieval",
                exc_info=True,
                extra={"component": "evidence-polisher"},
            )
            return None
        logger.info(
            "evidence polish completed",
            extra={
                "component": "evidence-polisher",
                "duration_ms": round((monotonic() - started) * 1000),
                "result_chars": len(polished),
            },
        )
        return polished or None

    async def invoke(self, user_text: str, memory_context: MemoryContext) -> RouteState:
        retrieval_query = contextualize_retrieval_query(user_text, memory_context)

        async def resolve_memory() -> str | None:
            answer = self._answer_memory(user_text, memory_context)
            models = _requested_models(retrieval_query)
            if answer is None and not models and (series := _care_series(user_text)):
                return _care_prompt(series)
            if answer is None and len(models) > 1 and not _requested_models(user_text) and (
                _SINGULAR_REFERENCE.search(user_text)
            ):
                return (
                    f"{_REFERENCE_PROMPT_PREFIX}{'、'.join(models)}{_REFERENCE_PROMPT_SUFFIX}"
                )
            if answer is None and not models and _REFERENCE_OPINION.fullmatch(re.sub(r"\s+", "", user_text)):
                return "你指的是哪一款？发一下完整型号或机身铭牌上的型号，我再帮你看。"
            if answer is None and self._memory_fallback is not None:
                answer = await self._memory_fallback(user_text, memory_context)
            return answer

        try:
            from langgraph.graph import END, START, StateGraph
        except ImportError:
            # The optional AI extra is not needed by lightweight unit tests.
            # Production images install it; this fallback preserves the same
            # semantics when only the core dependencies are present.
            answer = await resolve_memory()
            if answer is not None:
                return {
                    "user_text": user_text,
                    "memory_context": memory_context,
                    "memory_answer": answer,
                    "retrieval": None,
                    "polished_context": None,
                    "route": "memory",
                    "retrieval_query": retrieval_query,
                }
            retrieval = await self._retrieve(retrieval_query)
            polished = (
                await self._try_polish(user_text, retrieval)
                if retrieval.has_evidence
                else None
            )
            return {
                "user_text": user_text,
                "memory_context": memory_context,
                "memory_answer": None,
                "retrieval": retrieval,
                "polished_context": polished,
                "route": "knowledge" if retrieval.has_evidence else "insufficient",
                "retrieval_query": retrieval_query,
            }

        async def memory_context_node(_: RouteState) -> RouteState:
            return {"memory_context": memory_context}

        async def memory_intent_node(state: RouteState) -> RouteState:
            answer = await resolve_memory()
            return {
                "memory_answer": answer,
                "route": "memory" if answer is not None else "knowledge",
            }

        async def knowledge_node(state: RouteState) -> RouteState:
            return {"retrieval": await self._retrieve(retrieval_query)}

        async def polish_node(state: RouteState) -> RouteState:
            retrieval = state.get("retrieval")
            if retrieval is None or not retrieval.has_evidence:
                return {"polished_context": None}
            return {"polished_context": await self._try_polish(user_text, retrieval)}

        def evidence_gate_node(state: RouteState) -> RouteState:
            retrieval = state.get("retrieval")
            return {
                "route": "knowledge"
                if retrieval and retrieval.has_evidence
                else "insufficient"
            }

        def route_after_memory(state: RouteState) -> str:
            return "memory" if state.get("route") == "memory" else "knowledge"

        def route_after_evidence(state: RouteState) -> str:
            return "knowledge" if state.get("route") == "knowledge" else "insufficient"

        # LangGraph's current generic stubs cannot express a TypedDict that
        # contains our domain dataclasses on every supported release.  Keep
        # the integration boundary typed as RouteState while leaving the
        # third-party builder itself dynamic.
        graph: Any = StateGraph(RouteState)
        graph.add_node("memory_context", memory_context_node)
        graph.add_node("memory_intent", memory_intent_node)
        graph.add_node("knowledge_retrieval", knowledge_node)
        graph.add_node("evidence_gate", evidence_gate_node)
        graph.add_node("evidence_polish", polish_node)
        graph.add_edge(START, "memory_context")
        graph.add_edge("memory_context", "memory_intent")
        graph.add_conditional_edges(
            "memory_intent",
            route_after_memory,
            {"memory": END, "knowledge": "knowledge_retrieval"},
        )
        graph.add_edge("knowledge_retrieval", "evidence_gate")
        graph.add_conditional_edges(
            "evidence_gate",
            route_after_evidence,
            {"knowledge": "evidence_polish", "insufficient": END},
        )
        graph.add_edge("evidence_polish", END)
        result = await graph.compile().ainvoke(
            {
                "user_text": user_text,
                "memory_context": memory_context,
                "retrieval_query": retrieval_query,
            }
        )
        return cast(RouteState, result)


async def route_memory_then_knowledge(
    user_text: str,
    memory_context: MemoryContext,
    *,
    answer_memory: MemoryAnswer,
    memory_fallback: MemoryFallback | None = None,
    retrieve: Retriever,
    polish: EvidencePolisher | None = None,
) -> RouteState:
    """Convenience entry point used by ``AgentRuntime`` and tests."""

    return await MemoryKnowledgeRoute(
        answer_memory=answer_memory,
        memory_fallback=memory_fallback,
        retrieve=retrieve,
        polish=polish,
    ).invoke(user_text, memory_context)
