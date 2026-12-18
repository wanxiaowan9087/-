from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Protocol
from uuid import NAMESPACE_URL, uuid4, uuid5
from zoneinfo import ZoneInfo

from ..core.circuit_breaker import CircuitBreaker, CircuitOpen
from ..rag.citations import CitationService
from ..rag.evidence import (
    assess_evidence,
    claim_requires_binding,
    select_citation_hits,
    select_claim_evidence,
    select_extractive_followup_hits,
    select_query_evidence_hits,
)
from ..rag.models import Chunk, Citation, DocumentType, RetrievalResult, SearchHit
from ..rag.ports import RetrieverPort
from ..rag.retrieval import RetrievalUnavailable
from ..rag.retrieval_planning import _requested_models, is_collection_query, select_context_hits
from ..rag.security import (
    render_untrusted_context,
    scan_retrieved_content,
)
from .contracts import (
    AgentModelRequest,
    AgentRequest,
    AgentRunResult,
    CatalogProduct,
    ConversationMessage,
    ConversationMode,
    ErrorCode,
    MemoryContext,
    ModelDraft,
    RunStatus,
    StepStatus,
    StepType,
    ToolExecution,
    ToolOutcome,
    utc_now,
)
from .customer_skills import exact_model_overview, manual_reply, plan_support, pet_fit_answer, pet_fit_evidence, pet_fit_followup
from .customer_tools import (
    build_customer_tool_registry,
    reset_request_context,
    set_request_context,
)
from .household import (
    household_answer,
    household_pick,
    household_selection,
    resume_selection,
    shopping_budget_max,
)
from .memory import NullMemoryCoordinator
from .ports import ModelTimeout, ModelUnavailable, ReActEnginePort, TokenSink
from .profile import answer_color_recall, answer_device_recall, confirm_name, recorded_name
from .route_graph import (
    EvidencePolisher,
    MemoryFallback,
    is_specific_seasonal_care,
    route_memory_then_knowledge,
    short_model_overview,
)
from .safety import (
    DeterministicReviewPolicy,
    DraftGate,
    PolicyAction,
    PolicyDecision,
    PolicyInput,
    PromptInjectionDetector,
    classify_user_risk,
    required_fields_missing,
)
from .tooling import CancellationToken, ToolExecutor
from .tracing import RunStateMachine, TraceRecorder

logger = logging.getLogger(__name__)

_LABELED_LOCAL_PATH = re.compile(
    r"(?:文件路径|本地路径|file path|source path)\s*[:：]\s*`?file://[^\s`)\]）]+`?",
    flags=re.IGNORECASE,
)
_RAW_LOCAL_PATH = re.compile(r"`?file://[^\s`)\]）]+`?", flags=re.IGNORECASE)
_DOCUMENT_ID = re.compile(
    r"(?:文档\s*ID|document\s*ID)\s*[:：]\s*`?[0-9a-f-]{8,}`?",
    flags=re.IGNORECASE,
)
_DOCUMENT_VERSION = re.compile(
    r"(?:文档\s*)?(?:版本|version)\s*[:：]\s*`?[A-Za-z0-9._-]+`?",
    flags=re.IGNORECASE,
)
_INTERNAL_MODEL_REFERENCE = re.compile(
    r"(?i)(?:通义千问|千问|qwen|langgraph|react(?:\s*engine)?|agent(?:\s*runtime|\s*engine)?)"
)


def redact_local_source_paths(content: str) -> str:
    """Keep citations traceable internally without exposing local paths in model text."""
    redacted = _LABELED_LOCAL_PATH.sub("", content)
    redacted = _RAW_LOCAL_PATH.sub("受控知识库资料", redacted)
    redacted = _DOCUMENT_ID.sub("", redacted)
    redacted = _DOCUMENT_VERSION.sub("", redacted)
    redacted = re.sub(r"[（(]\s*[，,;；\s]*[）)]", "", redacted)
    # Collapse horizontal spacing only. Newlines are presentation semantics.
    return re.sub(r"[ \t]{2,}", " ", redacted).strip()


def redact_internal_model_references(content: str) -> str:
    """Prevent provider/framework names from leaking into public replies."""
    return _INTERNAL_MODEL_REFERENCE.sub("小智", content)


def _renumber_ordered_lists(content: str) -> str:
    """Normalize repeated model-generated ordered-list markers.

    Models occasionally emit ``1.`` for every item.  Renumber only markers at
    the beginning of a line (optionally indented), including items separated
    by wrapped explanatory prose. Inline numbers and dates are left untouched.
    """
    lines = content.splitlines()
    markers = [
        re.match(r"^\s*(\d+)[.、)]\s*.+?\s*$", line)
        for line in lines
    ]
    # A common provider failure is to emit ``1.`` for every top-level item.
    # Number all such markers in one answer, even when an item has wrapped
    # explanatory lines between it and the next marker.
    repeated_one_markers = (
        sum(bool(match and match.group(1) == "1") for match in markers) >= 2
        and all(not match or match.group(1) == "1" for match in markers)
    )
    if not repeated_one_markers:
        return content

    output: list[str] = []
    next_number = 1
    for line, match in zip(lines, markers, strict=True):
        if match:
            prefix_match = re.match(r"^(\s*)", line)
            prefix = prefix_match.group(1) if prefix_match else ""
            body = re.sub(r"^\s*\d+[.、)]\s*", "", line).strip()
            output.append(f"{prefix}{next_number}. {body}")
            next_number += 1
        else:
            output.append(line)
    return "\n".join(output)


def format_user_visible_answer(content: str) -> str:
    """Normalize compact model lists so each recommendation remains scannable."""
    # Table rows are structural line breaks. Sentence/list normalization must
    # not insert blank lines inside a cell or merge a source table into prose.
    tables: list[str] = []

    def preserve_table(match: re.Match[str]) -> str:
        tables.append(match.group(0))
        return f"\x00ZENMOP_TABLE_{len(tables) - 1}\x00"

    content = re.sub(
        r"(?m)^[ \t]*\|[^\n]*\n[ \t]*\|[ :|\-]+\|[ \t]*(?:\n[ \t]*\|[^\n]*)*",
        preserve_table,
        content,
    )
    # Strip emphasis first because providers often wrap the whole marker in
    # Markdown (``**1. item**``), which otherwise hides it from the list parser.
    content = re.sub(r"\*\*(.+?)\*\*", r"\1", content)
    content = _renumber_ordered_lists(content)
    formatted = re.sub(
        r"[ \t]+-[ \t]+(?=(?:\*\*)?[A-Z][A-Z0-9-]{1,})",
        "\n\n- ",
        content,
    )
    formatted = re.sub(r"(?<=[。！？!?])(?=[^\n])", "\n\n", formatted)
    formatted = re.sub(r"\n{3,}", "\n\n", formatted)
    formatted = re.sub(r"[ \t]{2,}", " ", formatted).strip()
    for index, table in enumerate(tables):
        formatted = formatted.replace(f"\x00ZENMOP_TABLE_{index}\x00", table)
    return formatted


def is_catalog_inventory_intent(text: str) -> bool:
    """Recognize exact catalog count/list questions before generic RAG."""
    compact = re.sub(r"\s+", "", text).casefold()
    inventory_markers = (
        "有多少",
        "一共多少",
        "一共有多少",
        "共有多少",
        "总共有多少",
        "多少产品",
        "多少种",
        "几种",
        "多少款",
        "多少个",
        "几款",
        "有哪些",
        "全部型号",
        "型号列表",
        "产品清单",
        "产品目录",
        "全系产品",
    )
    if not any(marker in compact for marker in inventory_markers):
        return False
    # “产品” is sufficient in this product-only assistant; explicit robot
    # terms are accepted as well for callers that phrase the question narrowly.
    return "产品" in compact or any(
        term in compact for term in ("机器人", "扫地机", "扫拖", "型号", "机型")
    )


def is_catalog_recommendation_intent(text: str) -> bool:
    """Recognize product-selection requests that can use curated catalog data.

    This deliberately stays narrower than a general ``推荐`` detector.  The
    runtime should only take the catalog fallback when the user is selecting a
    robot/product, and inventory questions are handled by the complete-catalog
    branch above.
    """

    compact = re.sub(r"\s+", "", text).casefold()
    if is_catalog_inventory_intent(compact):
        return False
    robot_subject = any(
        term in compact
        for term in (
            "机器人",
            "扫地机",
            "扫拖机",
            "扫拖机器人",
            "型号",
            "机型",
            "产品",
        )
    )
    selection_marker = any(
        term in compact
        for term in (
            "推荐",
            "建议买",
            "选购",
            "买什么",
            "买哪款",
            "哪一款",
            "哪款",
            "哪个型号",
            "什么型号",
            "帮我选",
            "适合我",
            "最适合",
        )
    )
    return (robot_subject and selection_marker) or household_selection(compact)


def compared_catalog_series(text: str) -> tuple[str, ...]:
    """Identify explicit comparisons of at least two curated product series."""
    compact = re.sub(r"[\s\-_]", "", text).casefold()
    comparison_markers = ("比较", "对比", "区别", "不同", "哪个好", "哪个更", "怎么选")
    if not any(marker in compact for marker in comparison_markers):
        return ()
    series = tuple(name for name in ("s8", "x9", "m6") if name in compact)
    return series if len(series) >= 2 else ()


def format_catalog_series_comparison(
    products: Sequence[CatalogProduct], series: Sequence[str]
) -> str:
    """Compare only catalog-backed models, without declaring a universal winner."""
    lines = ["这几个系列各有不同型号；我先按现有产品目录比较，不能只凭系列名断定哪款一定更值得买。"]
    for index, name in enumerate(series, 1):
        matches = sorted(
            (
                product
                for product in products
                if product.product_id.casefold().startswith(f"{name}-")
            ),
            key=lambda product: -product.price,
        )
        if not matches:
            continue
        descriptions = []
        for product in matches:
            highlights = "、".join(product.highlights[:2])
            scenes = "、".join(product.recommended_for[:2])
            descriptions.append(f"{product.name}：{highlights}；适合{scenes}")
        lines.append(f"{index}. {name.upper()} 系列：" + "。".join(descriptions) + "。")
    product_ids = {product.product_id for product in products}
    if {"s8-luna", "m6-terra"} <= product_ids and {"s8", "m6"} <= set(series):
        lines.append(
            "怎么选：重视夜间清洁和自动集尘，先看 S8 皓月；"
            "以木地板、瓷砖护理和水量调节为主，先看 M6 霞陶。"
            "如果面积或预算更小，再比较 S8 Air 与 M6 Mini。"
        )
    lines.append("如果你告诉我具体型号、地面材质、房屋面积和预算，我可以进一步帮你缩小选择范围。")
    return "\n\n".join(lines)


def format_catalog_inventory(
    products: Sequence[CatalogProduct], *, budget_max: int | None = None
) -> str:
    """Render the complete curated catalog without relying on top-k retrieval."""
    unique: dict[str, CatalogProduct] = {}
    for product in products:
        if product.product_id and product.product_id not in unique:
            unique[product.product_id] = product
    items = tuple(unique.values())
    if not items:
        return "当前没有可用的产品目录资料。"
    lines = [f"目前目录中共有 {len(items)} 款扫地机器人："]
    if budget_max is not None:
        lines = [f"目录中参考价不超过 {budget_max} 元的扫地机器人有 {len(items)} 款："]
    for index, product in enumerate(items, 1):
        price = f"，参考价 {product.price} 元" if product.price > 0 else ""
        lines.append(f"{index}. {product.name}（{product.model}）{price}")
    lines.append("如果你想知道哪一款适合你的家庭，请告诉我房屋面积、地面材质和预算。")
    return "\n".join(lines)


def format_catalog_recommendations(
    products: Sequence[CatalogProduct], *, budget_max: int | None = None, query: str = ""
) -> str:
    """Render a safe recommendation from the same records used for cards.

    Used for capped recommendations and when a model draft cannot be bound to
    catalog evidence. Filter before deduplication and top-k selection.
    """

    unique: dict[str, CatalogProduct] = {}
    for product in products:
        if budget_max is not None and not 0 < product.price <= budget_max:
            continue
        if product.product_id and product.product_id not in unique:
            unique[product.product_id] = product
    items = tuple(unique.values())[:3]
    if not items:
        return "当前没有可用的产品目录资料。"

    lines = ["我根据当前产品目录，先给你推荐以下型号："]
    if budget_max is not None:
        lines = [f"按参考价不超过 {budget_max} 元筛选，可以先比较这几款："]
        if "木地板" in query and not any("木地板" in p.recommended_for for p in items):
            lines.insert(0, "这些机型的目录未注明适合木地板，不能确认木地板适配性。")
    for index, product in enumerate(items, 1):
        details: list[str] = []
        if product.highlights:
            details.append(f"特点：{'、'.join(product.highlights)}")
        if product.recommended_for:
            details.append(f"适合：{'、'.join(product.recommended_for)}")
        if product.price > 0:
            details.append(f"参考价：{product.price} 元")
        suffix = f"，{'；'.join(details)}" if details else ""
        lines.append(f"{index}. {product.name}（{product.model}）{suffix}")
    if budget_max is None:
        lines.append("如果你告诉我房屋面积、地面材质和预算，我可以继续帮你缩小范围。")
    return "\n".join(lines)


def _humanize_recalled_message(content: str) -> str:
    """Remove internal speaker labels before quoting an older turn."""
    cleaned = redact_internal_model_references(redact_local_source_paths(content))
    cleaned = re.sub(
        r"(?im)^\s*(?:你|小智|assistant|assistant_message|agent)\s*[:：]\s*",
        "",
        cleaned,
    )
    return format_user_visible_answer(cleaned)[:2000]


IDENTITY_INTENT_PATTERNS = (
    "你是谁",
    "你能做什么",
    "你可以做什么",
    "你会什么",
    "你会做什么",
    "你会干什么",
    "你都会什么",
    "你会哪些",
    "你能干嘛",
    "你能做啥",
    "你能帮我什么",
    "你能帮我做什么",
    "你能提供哪些帮助",
    "你的功能",
    "介绍一下你自己",
    "介绍一下小智",
    "介绍小智",
    "怎么上传知识",
    "如何上传知识",
    "上传新文件",
    "上传资料",
    "知识库怎么更新",
)

MODEL_IDENTITY_PATTERNS = (
    "\u4ec0\u4e48\u6a21\u578b",
    "\u4ec0\u4e48\u5927\u6a21\u578b",
    "\u4f60\u662f\u6a21\u578b\u5417",
    "\u4f60\u662f\u4e0d\u662f\u5c0f\u667a",
    "\u4f60\u662f\u5c0f\u667a\u5417",
    "qwen",
    "\u901a\u4e49",
    "\u5343\u95ee",
    "\u5e95\u5c42\u6a21\u578b",
    "\u6a21\u578b\u63d0\u4f9b\u5546",
)

PROFILE_INTENT_PATTERNS = (
    "我的个人信息",
    "我的资料",
    "用户信息",
    "我的使用习惯",
    "我的偏好",
    "我叫什么",
    "我的名字",
    "我是谁",
    "用户是谁",
)
USER_NAME_INTENT_PATTERNS = ("我叫什么", "我的名字", "我是谁", "用户是谁")
RECENT_HISTORY_INTENT_PATTERNS = (
    "刚才说了什么",
    "刚才说什么",
    "刚才我们说了什么",
    "刚才我们说什么",
    "刚才聊了什么",
    "刚才我们聊了什么",
    "刚才问了什么",
    "上一条说了什么",
    "上一句说了什么",
    "回顾刚才",
    "总结刚才",
)
USAGE_SUMMARY_INTENT_PATTERNS = (
    "总结我的使用情况",
    "总结我的使用习惯",
    "我的使用总结",
    "平台使用总结",
    "使用报告",
)

_CHINA_TIME_ZONE = ZoneInfo("Asia/Shanghai")
_WEEKDAY_NAMES = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")


def answer_calendar_intent(user_text: str, *, now: datetime | None = None) -> str | None:
    """Answer explicit current-date questions without sending them to the RAG policy."""
    compact = re.sub(r"\s+", "", user_text)
    asks_today = any(marker in compact for marker in ("今天", "今日", "现在", "当前"))
    asks_calendar = any(
        marker in compact
        for marker in (
            "星期几",
            "周几",
            "礼拜几",
            "几号",
            "日期",
            "几月几日",
        )
    )
    if not asks_today or not asks_calendar:
        return None
    current = (now or datetime.now(UTC)).astimezone(_CHINA_TIME_ZONE)
    return (
        f"今天是 {current.year} 年 {current.month} 月 {current.day} 日，"
        f"{_WEEKDAY_NAMES[current.weekday()]}。"
    )


def classify_meaningless_input(text: str) -> bool:
    compact = re.sub(r"\s+", "", text).casefold()
    if not compact:
        return True
    # Unicode \w is not reliable across clients with mixed encodings. Treat
    # input as meaningful when it contains a letter, CJK character, or digit;
    # punctuation-only and numeric-only messages are otherwise ignored.
    if not re.search(r"[A-Za-z\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]", compact):
        return True
    return compact in {"嗯", "嗯嗯", "好的", "好", "ok", "okay", "收到", "谢谢"}


def answer_greeting_intent(user_text: str) -> str | None:
    """Answer a standalone greeting before it can enter knowledge retrieval."""

    compact = re.sub(r"[\s，。！？!?、,.~～]+", "", user_text).casefold()
    if not compact or len(compact) > 12:
        return None
    if not re.fullmatch(
        r"(?:你好|您好|嗨|嗨喽|哈喽|hello|hi|早上好|上午好|下午好|晚上好|在吗|在不在)"
        r"(?:呀|啊|喽|哦|呢)?",
        compact,
    ):
        return None
    return "你好，我是小智。你可以直接告诉我扫地机器人的型号、使用场景或想解决的问题。"


def answer_profile_intent(user_text: str, context: MemoryContext) -> str | None:
    compact = re.sub(r"\s+", "", user_text)
    compact = re.sub(r"我(?:现在|如今|目前)(?=叫)", "我", compact)
    compact = compact.replace("我叫做什么", "我叫什么")
    if re.fullmatch(r"(?:那|那么)?我呢[？?。]*", compact):
        return "你想问我记得你的哪些信息，还是想让我按你家的情况推荐一款扫地机器人？"
    if scoped := (
        answer_device_recall(compact, context)
        or answer_color_recall(compact, context)
        or confirm_name(compact, context)
    ):
        return scoped
    if not any(pattern in compact for pattern in PROFILE_INTENT_PATTERNS):
        return None
    if any(pattern in compact for pattern in USER_NAME_INTENT_PATTERNS):
        if name := recorded_name(context):
            return f"记得，你之前告诉我你叫{name}。"
        return "我目前没有足够的个人资料来确认你的称呼。"
    if plan_support(compact).skills or _requested_models(compact):
        return None
    facts = [fact.content for fact in context.facts if fact.active]
    preferences = [fact for fact in facts if "偏好" in fact or "喜欢" in fact or "请用" in fact]
    if "我的偏好" in compact:
        return "你说过的偏好有" + "、".join(preferences) + "。" if preferences else "暂未记录偏好。"
    lines = [f"会话摘要：{context.summary}" if context.summary else "会话摘要：暂无已生成摘要。"]
    lines.append("我记得的相关信息：" + ("；".join(facts) if facts else "暂时没有"))
    lines.append("你的使用偏好：" + ("；".join(preferences) if preferences else "暂时没有稳定记录"))
    return "\n".join(lines)


def answer_recent_history_intent(user_text: str, context: MemoryContext) -> str | None:
    """Answer explicit conversation-recall questions from the scoped message window.

    ``prepare_chat`` persists the current user message before the runtime builds
    context, so the last matching user message must be removed first.  Without
    this rule, "我刚才说了什么" would simply echo itself instead of recalling
    the preceding turn.
    """
    compact = re.sub(r"\s+", "", user_text)
    if not any(pattern in compact for pattern in RECENT_HISTORY_INTENT_PATTERNS):
        return None
    messages = list(context.window)
    if (
        messages
        and messages[-1].role == "user"
        and re.sub(r"\s+", "", messages[-1].content) == compact
    ):
        messages.pop()
    messages = [message for message in messages if message.content.strip()]
    if not messages:
        if context.summary:
            return f"当前短期窗口里没有更早的消息。较早的会话摘要是：{context.summary}"
        return "当前会话里还没有可以回顾的上一条内容。"

    if "我刚才" in compact or "我上一" in compact:
        previous = next((item for item in reversed(messages) if item.role == "user"), None)
        if previous is None:
            return "当前会话里还没有可以回顾的上一条用户消息。"
        return f"你刚才说的是：“{_humanize_recalled_message(previous.content)}”"
    if "你刚才" in compact or "你上一" in compact:
        previous = next((item for item in reversed(messages) if item.role == "assistant"), None)
        if previous is None:
            return "当前会话里还没有可以回顾的小智上一条回答。"
        return f"小智刚才回答的是：“{_humanize_recalled_message(previous.content)}”"

    recent = messages[-4:]
    user_turn = next((item for item in reversed(recent) if item.role == "user"), None)
    assistant_turn = next((item for item in reversed(recent) if item.role == "assistant"), None)
    if user_turn and assistant_turn:
        return (
            f"刚才你提到：“{_humanize_recalled_message(user_turn.content)}”。"
            f"小智当时回复：“{_humanize_recalled_message(assistant_turn.content)}”"
        )
    if user_turn:
        return f"刚才你提到：“{_humanize_recalled_message(user_turn.content)}”"
    if assistant_turn:
        return f"小智刚才回复：“{_humanize_recalled_message(assistant_turn.content)}”"
    return "当前会话里还没有可以回顾的内容。"


def answer_memory_intent(user_text: str, context: MemoryContext) -> str | None:
    """Single memory-routing entry: short-term recall, then durable user facts."""
    return (
        household_answer(user_text, context)
        or answer_recent_history_intent(user_text, context)
        or answer_profile_intent(user_text, context)
    )


def answer_identity_intent(user_text: str) -> str | None:
    compact = re.sub(r"\s+", "", user_text.lower())
    if any(pattern in compact for pattern in MODEL_IDENTITY_PATTERNS):
        return (
            "我是小智，ZENMOP 的智能客服助手。我会基于受控知识库协助处理机器人选购、"
            "使用、维护、故障排查和已授权的使用报告问题。"
        )
    if not any(pattern in compact for pattern in IDENTITY_INTENT_PATTERNS):
        return None
    return (
        "我是小智智能客服，专门处理扫地和扫拖机器人相关问题。"
        "我会优先基于已接入的产品资料回答选购、使用、维护和故障排查问题；"
        "对于资料无法支持的内容，我会明确说明目前无法确认，避免编造；资料更新请联系管理员处理。"
    )


class MemoryRuntimePort(Protocol):
    async def build_context(self, session_id: str, subject_id: str) -> MemoryContext: ...

    async def extract_best_effort(
        self, subject_id: str, source: ConversationMessage
    ) -> str | None: ...


class UsageSummaryRuntimePort(Protocol):
    async def get(self, subject_id: str) -> object | None: ...


@dataclass(frozen=True)
class RuntimeConfig:
    confidence_threshold: float = 0.65
    citation_limit: int = 3
    retrieval_timeout_seconds: float = 12.0
    generation_timeout_seconds: float = 30.0

    def __post_init__(self) -> None:
        if not 0.0 <= self.confidence_threshold <= 1.0:
            raise ValueError("confidence_threshold must be between 0 and 1")
        if self.generation_timeout_seconds <= 0:
            raise ValueError("generation timeout must be positive")
        if self.retrieval_timeout_seconds <= 0:
            raise ValueError("retrieval timeout must be positive")
        if self.citation_limit < 1:
            raise ValueError("citation_limit must be positive")


class AgentRuntime:
    """Deep runtime interface around ReAct, retrieval, memory, and policy."""

    def __init__(
        self,
        *,
        react_engine: ReActEnginePort,
        retriever: RetrieverPort,
        memory: MemoryRuntimePort | None = None,
        usage_summary: UsageSummaryRuntimePort | None = None,
        policy: DeterministicReviewPolicy | None = None,
        citation_service: CitationService | None = None,
        injection_detector: PromptInjectionDetector | None = None,
        draft_gate: DraftGate | None = None,
        config: RuntimeConfig = RuntimeConfig(),
        evidence_polisher: EvidencePolisher | None = None,
        memory_fallback: MemoryFallback | None = None,
    ) -> None:
        self._react_engine = react_engine
        self._generation_guard = CircuitBreaker("chat_generation", failures=(ModelTimeout,))
        self._retriever = retriever
        self._memory = memory or NullMemoryCoordinator()
        self._usage_summary = usage_summary
        self._policy = policy or DeterministicReviewPolicy(
            confidence_threshold=config.confidence_threshold
        )
        self._citations = citation_service or CitationService()
        self._detector = injection_detector or PromptInjectionDetector()
        self._draft_gate = draft_gate or DraftGate()
        self._config = config
        self._evidence_polisher = evidence_polisher
        self._memory_fallback = memory_fallback

    @property
    def supports_token_streaming(self) -> bool:
        return bool(getattr(self._react_engine, "supports_token_streaming", False))

    async def execute(
        self,
        request: AgentRequest,
        *,
        cancellation: CancellationToken | None = None,
        on_token: TokenSink | None = None,
    ) -> AgentRunResult:
        token = cancellation or CancellationToken()
        run_id = request.run_id or str(uuid4())
        state = RunStateMachine()
        trace = TraceRecorder()
        state.transition(RunStatus.RUNNING)
        degraded: list[str] = []

        try:
            token.checkpoint()
            context_token = set_request_context(request.subject_id, request.session_id)
            if request.report_tool_executions:
                self._record_tool_executions(trace, request.report_tool_executions)
            identity_answer = (
                answer_identity_intent(request.user_text)
                if request.mode is ConversationMode.CHAT else None
            )
            if identity_answer is not None:
                step = trace.start(
                    StepType.POLICY,
                    "answering supported assistant identity and usage intent",
                )
                state.transition(RunStatus.COMPLETED)
                trace.finish(
                    step,
                    StepStatus.SUCCEEDED,
                    "deterministic identity answer selected before retrieval",
                )
                memory_warning = await self._extract_memory(request)
                return AgentRunResult(
                    run_id=run_id,
                    status=state.status,
                    public_content=identity_answer,
                    candidate_content=None,
                    citations=(),
                    trace=trace.snapshot(),
                    confidence=1.0,
                    confidence_threshold=self._config.confidence_threshold,
                    degraded_dependencies=(),
                    memory_warning=memory_warning,
                    model_name="deterministic-identity",
                    retrieval_strategy="identity-intent",
                )
            greeting_answer = answer_greeting_intent(request.user_text)
            if greeting_answer is not None:
                step = trace.start(
                    StepType.POLICY,
                    "answering standalone greeting before retrieval",
                )
                state.transition(RunStatus.COMPLETED)
                trace.finish(
                    step,
                    StepStatus.SUCCEEDED,
                    "deterministic greeting answer selected before retrieval",
                )
                memory_warning = await self._extract_memory(request)
                return AgentRunResult(
                    run_id=run_id,
                    status=state.status,
                    public_content=greeting_answer,
                    candidate_content=None,
                    citations=(),
                    trace=trace.snapshot(),
                    confidence=1.0,
                    confidence_threshold=self._config.confidence_threshold,
                    degraded_dependencies=(),
                    memory_warning=memory_warning,
                    model_name="deterministic-greeting",
                    retrieval_strategy="greeting-intent",
                )
            calendar_answer = (
                answer_calendar_intent(request.user_text)
                if request.mode is ConversationMode.CHAT else None
            )
            if calendar_answer is not None:
                step = trace.start(
                    StepType.POLICY,
                    "answering deterministic calendar intent before retrieval",
                )
                state.transition(RunStatus.COMPLETED)
                trace.finish(
                    step,
                    StepStatus.SUCCEEDED,
                    "deterministic China-time calendar answer selected before retrieval",
                )
                memory_warning = await self._extract_memory(request)
                return AgentRunResult(
                    run_id=run_id,
                    status=state.status,
                    public_content=calendar_answer,
                    candidate_content=None,
                    citations=(),
                    trace=trace.snapshot(),
                    confidence=1.0,
                    confidence_threshold=self._config.confidence_threshold,
                    degraded_dependencies=(),
                    memory_warning=memory_warning,
                    model_name="deterministic-calendar",
                    retrieval_strategy="calendar-intent",
                )
            memory_context = await self._prepare_memory(request, trace, degraded)
            remember_statement = getattr(self._memory, "remember_statement", None)
            if remember_statement is not None:
                try:
                    confirmation = await remember_statement(
                        request.subject_id,
                        ConversationMessage(
                            message_id=request.user_message_id,
                            role="user",
                            content=request.user_text,
                            created_at=utc_now(),
                        ),
                    )
                except Exception:
                    logger.warning(
                        "explicit memory update degraded", exc_info=True,
                        extra={"component": "memory"},
                    )
                    confirmation = None
                    degraded.append("memory_update_degraded")
                if confirmation is not None:
                    state.transition(RunStatus.COMPLETED)
                    return AgentRunResult(
                        run_id=run_id,
                        status=state.status,
                        public_content=confirmation,
                        candidate_content=None,
                        citations=(),
                        trace=trace.snapshot(),
                        confidence=1.0,
                        confidence_threshold=self._config.confidence_threshold,
                        degraded_dependencies=tuple(dict.fromkeys(degraded)),
                        model_name="personal-memory",
                        retrieval_strategy="explicit-user-assertion",
                    )
            compact_request = re.sub(r"\s+", "", request.user_text)
            if request.mode is ConversationMode.CHAT and any(
                pattern in compact_request for pattern in USAGE_SUMMARY_INTENT_PATTERNS
            ):
                if self._usage_summary is None:
                    # Keep isolated runtime tests and non-platform adapters useful;
                    # the production bootstrap always supplies the durable snapshot provider.
                    usage_summary_answer = (
                        answer_profile_intent(request.user_text, memory_context)
                        or "当前还没有可用的使用总结。"
                    )
                else:
                    registry = build_customer_tool_registry(
                        usage_summary_provider=self._usage_summary
                    )
                    call = await ToolExecutor(registry).execute(
                        "get_user_usage_summary", {}, cancellation=token
                    )
                    trace.record_tool(call)
                    token.checkpoint()
                    if call.outcome is ToolOutcome.SUCCEEDED and call.result_preview:
                        usage_summary_answer = call.result_preview
                    else:
                        degraded.append(call.tool_name)
                        usage_summary_answer = (
                            "暂时读不到你的使用记录，请稍后再试。"
                            "你也可以直接告诉我想了解哪款机器。"
                        )
                state.transition(RunStatus.COMPLETED)
                memory_warning = await self._extract_memory(request)
                return AgentRunResult(
                    run_id=run_id,
                    status=state.status,
                    public_content=usage_summary_answer,
                    candidate_content=None,
                    citations=(),
                    trace=trace.snapshot(),
                    confidence=1.0,
                    confidence_threshold=self._config.confidence_threshold,
                    degraded_dependencies=tuple(dict.fromkeys(degraded)),
                    memory_warning=memory_warning,
                    model_name="deterministic-user-usage-summary",
                    retrieval_strategy="usage-summary-snapshot",
                )
            if classify_meaningless_input(request.user_text):
                state.transition(RunStatus.COMPLETED)
                message = "请继续描述具体需求，例如机器人型号、故障现象、使用场景或报告月份。"
                if memory_context.window or memory_context.summary:
                    message = "我还在当前会话中。请补充完整问题，或继续上一个问题的具体细节。"
                return AgentRunResult(
                    run_id=run_id,
                    status=state.status,
                    public_content=message,
                    candidate_content=None,
                    citations=(),
                    trace=trace.snapshot(),
                    confidence=1.0,
                    confidence_threshold=self._config.confidence_threshold,
                    degraded_dependencies=tuple(dict.fromkeys(degraded)),
                    model_name="deterministic-input-guard",
                    retrieval_strategy="input-guard",
                )
            selection = resume_selection(request.user_text, memory_context)
            budget_max = (
                shopping_budget_max(request.user_text)
                if request.mode is ConversationMode.CHAT else None
            )
            catalog_checked = request.catalog_checked or bool(request.catalog_products)
            if budget_max is not None:
                request = replace(
                    request,
                    catalog_products=tuple(
                        p for p in request.catalog_products
                        if p.product_id and 0 < p.price <= budget_max
                    ),
                )
            needs_manual = any(
                skill.key in {"care", "fault", "power"}
                for skill in plan_support(request.user_text).skills
            )
            inventory = is_catalog_inventory_intent(request.user_text)
            bounded_selection = (
                budget_max is not None and not needs_manual
                and (is_catalog_recommendation_intent(selection) or inventory)
            )
            safe_pick = (
                request.mode is ConversationMode.CHAT and not request.user_requested_human
                and not any(classify_user_risk(request.user_text))
                and not self._detector.scan(request.user_text, source="user")
            )
            pick = (
                household_pick(selection, request.catalog_products)
                if request.catalog_products and safe_pick else None
            )
            if bounded_selection and not request.catalog_products and safe_pick:
                pick = (
                    f"当前目录里没有参考价在 {budget_max} 元以内的机型。你愿意调整预算吗？"
                    if catalog_checked else "暂时无法核对目录价格，请稍后再试。"
                )
            if pick or (request.catalog_products and inventory and safe_pick):
                step = trace.start(
                    StepType.TOOL,
                    "matching shopping constraints" if pick else "reading robot catalog",
                )
                state.transition(RunStatus.COMPLETED)
                trace.finish(
                    step,
                    StepStatus.SUCCEEDED if catalog_checked else StepStatus.FAILED,
                    f"catalog matched: {len(request.catalog_products)} products"
                    if catalog_checked else "catalog prices unavailable",
                )
                pick_citations: tuple[Citation, ...] = ()
                if pick:
                    selected_models = set(_requested_models(pick))
                    selected = [p for p in request.catalog_products if p.model in selected_models]
                    evidence = _with_catalog_evidence(
                        RetrievalResult(hits=(), confidence=0.0), selected
                    )
                    pick_citations = self._citations.build(evidence.hits, limit=2)
                memory_warning = await self._extract_memory(request)
                return AgentRunResult(
                    run_id=run_id,
                    status=state.status,
                    public_content=pick or format_catalog_inventory(
                        request.catalog_products, budget_max=budget_max
                    ),
                    candidate_content=None,
                    citations=pick_citations,
                    trace=trace.snapshot(),
                    confidence=1.0 if catalog_checked else 0.0,
                    confidence_threshold=self._config.confidence_threshold,
                    degraded_dependencies=tuple(dict.fromkeys(degraded)),
                    memory_warning=memory_warning,
                    model_name="curated-catalog",
                    retrieval_strategy=(
                        "catalog-budget" if bounded_selection
                        else "catalog-household" if pick else "catalog-inventory"
                    ),
                )
            compared_series = compared_catalog_series(request.user_text)
            if request.catalog_products and compared_series and not needs_manual and safe_pick:
                step = trace.start(StepType.TOOL, "comparing curated catalog series")
                matching_products = tuple(
                    product
                    for product in request.catalog_products
                    if any(
                        product.product_id.casefold().startswith(f"{name}-")
                        for name in compared_series
                    )
                )
                available_series = {
                    product.product_id.casefold().split("-", 1)[0]
                    for product in matching_products
                }
                if set(compared_series) <= available_series:
                    state.transition(RunStatus.COMPLETED)
                    trace.finish(
                        step, StepStatus.SUCCEEDED,
                        "catalog series comparison grounded in MCP records",
                    )
                    memory_warning = await self._extract_memory(request)
                    return AgentRunResult(
                        run_id=run_id,
                        status=state.status,
                        public_content=format_catalog_series_comparison(
                            matching_products, compared_series
                        ),
                        candidate_content=None,
                        citations=(),
                        trace=trace.snapshot(),
                        confidence=1.0,
                        confidence_threshold=self._config.confidence_threshold,
                        degraded_dependencies=tuple(dict.fromkeys(degraded)),
                        memory_warning=memory_warning,
                        model_name="curated-catalog",
                        retrieval_strategy="catalog-series-comparison",
                    )
                trace.finish(step, StepStatus.FAILED, "requested series missing from catalog")
            # Explicit LangGraph route: inspect durable memory first, then
            # perform grounded retrieval.  This keeps ordinary questions from
            # being answered with unrelated profile/device data and gives the
            # no-evidence policy a single, deterministic entry point.
            route = await route_memory_then_knowledge(
                request.user_text,
                memory_context,
                answer_memory=answer_memory_intent,
                memory_fallback=self._memory_fallback,
                retrieve=lambda query: self._retrieve(query, trace, degraded),
                polish=self._evidence_polisher,
            )
            profile_answer = route.get("memory_answer")
            if profile_answer is not None:
                state.transition(RunStatus.COMPLETED)
                memory_warning = await self._extract_memory(request)
                return AgentRunResult(
                    run_id=run_id,
                    status=state.status,
                    public_content=profile_answer,
                    candidate_content=None,
                    citations=(),
                    trace=trace.snapshot(),
                    confidence=1.0,
                    confidence_threshold=self._config.confidence_threshold,
                    degraded_dependencies=tuple(dict.fromkeys(degraded)),
                    memory_warning=memory_warning,
                    model_name="deterministic-user-context",
                    retrieval_strategy="memory-context",
                )
            token.checkpoint()
            retrieval = route.get("retrieval")
            if retrieval is None:
                retrieval = RetrievalResult(hits=(), confidence=0.0, strategy="memory-route")
            if request.catalog_products:
                if bounded_selection:
                    # Only the priced catalog rows can establish affordability. Preserve
                    # source-conflict flags and both pre- and post-generation policy gates.
                    retrieval = replace(retrieval, hits=())
                retrieval = _with_catalog_evidence(retrieval, request.catalog_products)
            if request.mode is ConversationMode.REPORT and request.report_context:
                retrieval = _with_report_evidence(retrieval, request)
            grounded_query = route.get("retrieval_query", request.user_text)
            plan = (
                plan_support(grounded_query, retrieval.intent_topics)
                if request.mode is ConversationMode.CHAT else None
            )
            if plan:
                step = trace.start(StepType.REASONING, "planning support reply")
                trace.finish(step, StepStatus.SUCCEEDED, plan.summary)
            context_hits = select_context_hits(
                grounded_query, retrieval.hits,
                section_groups=plan.evidence_groups(grounded_query) if plan else (),
            )
            evidence_assessment = assess_evidence(
                grounded_query,
                context_hits,
                confidence=retrieval.confidence,
                allow_filter_reinstallation=(
                    request.mode is ConversationMode.CHAT
                    and grounded_query == request.user_text.strip()
                ),
            )
            filter_candidate = evidence_assessment.filter_reinstallation_candidate
            filter_hit = filter_candidate if evidence_assessment.supported else None
            rendered_evidence = render_untrusted_context(context_hits)
            if grounded_query != request.user_text:
                rendered_evidence = (
                    "本轮追问结合当前会话后的问题范围（不是产品事实）："
                    f"{grounded_query}\n\n{rendered_evidence}"
                )
            polished_context = route.get("polished_context")
            if polished_context:
                rendered_evidence = (
                    "千问整理的事实摘要（仅供组织语言，不能替代下方原始证据）：\n"
                    f"{polished_context}\n\n{rendered_evidence}"
                )
            token.checkpoint()

            user_injection = self._detector.scan(request.user_text, source="user")
            retrieved_injection = scan_retrieved_content(context_hits, self._detector)
            for guide_hit in evidence_assessment.filter_guide_hits:
                # Competing or malformed guide fragments may be below the normal scan threshold.
                chunk = guide_hit.chunk
                retrieved_injection += self._detector.scan(
                    chunk.content, source=f"retrieved:{chunk.chunk_id}"
                )
            high_risk, sensitive_claim, warranty_claim = classify_user_risk(request.user_text)
            missing_required_fields = required_fields_missing(request.user_text)
            citation_limit = (
                len(context_hits)
                if is_collection_query(request.user_text)
                else self._config.citation_limit
            )
            preliminary_hits = (filter_hit,) if filter_hit else select_query_evidence_hits(
                grounded_query,
                context_hits,
                limit=citation_limit,
            )
            fallback = (
                manual_reply(
                    grounded_query, plan_support(grounded_query), context_hits, citation_limit
                )
                if plan and not (high_risk or sensitive_claim or warranty_claim
                                 or evidence_assessment.knowledge_boundary_unsupported)
                else None
            )
            overview = None
            if (
                request.mode is ConversationMode.CHAT
                and (overview_model := short_model_overview(request.user_text))
                and grounded_query == f"{overview_model} 使用说明 型号定位 介绍"
                and not (high_risk or sensitive_claim or warranty_claim)
            ):
                overview = exact_model_overview(overview_model, context_hits)
                if overview:
                    fallback = overview
                    preliminary_hits = tuple(
                        hit for hit in context_hits if hit.chunk.chunk_id in overview.cited_chunk_ids
                    )
            if filter_hit:
                fallback = ModelDraft(
                    content=(
                        "别马上装。请等滤网完全干燥后再装回。"
                        "滤网能否水洗，请以对应型号的说明书为准。"
                    ),
                    cited_chunk_ids=(filter_hit.chunk.chunk_id,),
                    model_name="deterministic-filter-care",
                )
            seasonal_care = bool(fallback and is_specific_seasonal_care(grounded_query))
            use_manual = bool(
                fallback and (
                    overview or filter_hit or seasonal_care or "vector_store" in retrieval.degraded_dependencies
                )
            )
            preliminary_citations = self._citations.build(
                preliminary_hits,
                limit=citation_limit,
            )
            preliminary_validation = self._citations.validate(
                preliminary_citations,
                [hit.chunk for hit in context_hits],
            )
            preliminary_decision = self._policy.decide(
                PolicyInput(
                    confidence=retrieval.confidence,
                    has_evidence=bool(context_hits),
                    citations_valid=(bool(preliminary_citations) and preliminary_validation.valid),
                    evidence_reliable=evidence_assessment.supported or use_manual,
                    knowledge_boundary_unsupported=(
                        evidence_assessment.knowledge_boundary_unsupported
                    ),
                    high_risk=high_risk,
                    safety_or_repair_claim=sensitive_claim,
                    warranty_claim=warranty_claim,
                    missing_required_fields=missing_required_fields,
                    conflicting_sources=retrieval.conflicting_sources,
                    prompt_injection=bool(user_injection or retrieved_injection),
                    user_requested_human=request.user_requested_human,
                )
            )
            # A plain pet-fit question about the spot cleaner can be answered
            # from its exact task/boundary paragraph even if semantic ranking
            # is degraded. No cross-SKU claim is included without its own source.
            if (
                request.mode is ConversationMode.CHAT
                and _requested_models(grounded_query) == ("M6-SPOT",)
                and pet_fit_followup(request.user_text)
                and not (
                    high_risk or sensitive_claim or warranty_claim or missing_required_fields
                    or user_injection or retrieved_injection or retrieval.conflicting_sources
                    or evidence_assessment.knowledge_boundary_unsupported or request.user_requested_human
                )
            ):
                spot = pet_fit_evidence("M6-SPOT", retrieval.hits)
                if spot and not scan_retrieved_content((spot,), self._detector):
                    comb = pet_fit_evidence("X9-COMB", retrieval.hits)
                    if comb is None:
                        alternative = await self._retrieve(
                            "X9-COMB 宠物毛发 分段胶刷 适合什么任务", trace, degraded,
                        )
                        if not alternative.conflicting_sources:
                            comb = pet_fit_evidence("X9-COMB", alternative.hits)
                    if comb and scan_retrieved_content((comb,), self._detector):
                        comb = None
                    selected = (spot, comb) if comb else (spot,)
                    fit_sources = self._citations.build(selected, limit=len(selected))
                    verified = self._citations.validate(fit_sources, [hit.chunk for hit in selected])
                    hard_evidence_confidence = max(retrieval.confidence, self._config.confidence_threshold)
                    fit_decision = self._policy.decide(PolicyInput(
                        confidence=hard_evidence_confidence,
                        has_evidence=True,
                        evidence_reliable=True,
                        citations_valid=len(fit_sources) == len(selected) and verified.valid,
                    ))
                    if fit_decision.action is PolicyAction.PUBLISH:
                        step = trace.start(StepType.POLICY, "checking exact task-fit passages")
                        trace.finish(step, StepStatus.SUCCEEDED, "spot-cleaning limits and supported pet-fit evidence")
                        state.transition(RunStatus.COMPLETED)
                        return AgentRunResult(
                            run_id=run_id, status=state.status,
                            public_content=pet_fit_answer("M6-SPOT", comb is not None),
                            candidate_content=None, citations=fit_sources, trace=trace.snapshot(),
                            confidence=hard_evidence_confidence, confidence_threshold=self._config.confidence_threshold,
                            degraded_dependencies=tuple(dict.fromkeys(degraded)),
                            memory_warning=await self._extract_memory(request),
                            model_name="deterministic-task-fit",
                            retrieval_strategy=retrieval.strategy,
                        )

            if preliminary_decision.action is not PolicyAction.PUBLISH:
                candidate = (
                    "检测到需要人工确认的请求，未生成可发布结论。"
                    if preliminary_decision.action is PolicyAction.WITHHOLD_FOR_REVIEW
                    else ""
                )
                return await self._finalize_without_model(
                    request=request,
                    run_id=run_id,
                    state=state,
                    trace=trace,
                    retrieval=retrieval,
                    decision=preliminary_decision,
                    candidate=candidate,
                    citations=preliminary_citations,
                    degraded=degraded,
                )

            generation_step = trace.start(StepType.GENERATION, "preparing grounded reply")
            try:
                model_request = AgentModelRequest(
                    run_id=run_id,
                    mode=request.mode,
                    user_text=request.user_text,
                    rendered_context=rendered_evidence,
                    # prepare_chat stores the turn before generation. A retry may
                    # target an earlier message, and equal text can be intentional.
                    short_term_messages=tuple(
                        message for message in memory_context.window
                        if message.role != "user" or message.message_id != request.user_message_id
                    ),
                    conversation_summary=memory_context.summary,
                    long_term_facts=memory_context.facts,
                    report_scope=request.report_scope,
                    report_context=request.report_context,
                    resolved_user_text=grounded_query,
                    intent_topics=retrieval.intent_topics,
                )
                if bounded_selection and request.catalog_products:
                    hits = context_hits[: min(3, citation_limit)]
                    by_id = {p.product_id: p for p in request.catalog_products}
                    draft = ModelDraft(
                        content=format_catalog_recommendations(
                            [by_id[str(hit.chunk.metadata["product_id"])] for hit in hits],
                            budget_max=budget_max, query=selection,
                        ),
                        cited_chunk_ids=tuple(hit.chunk.chunk_id for hit in hits),
                        model_name="curated-catalog",
                    )
                elif use_manual and fallback:
                    draft = fallback
                else:
                    try:
                        with self._generation_guard.attempt():
                            draft = await self._generate(model_request, token, on_token)
                    except CircuitOpen as exc:
                        raise ModelUnavailable("chat generation cooling down") from exc
                token.checkpoint()
                trace.finish(
                    generation_step, StepStatus.SUCCEEDED,
                    "budget-matched catalog rows" if bounded_selection and request.catalog_products
                    else "filter care: verified drying rule" if filter_hit
                    else "seasonal care: verified routine manual rows" if seasonal_care
                    else "single-model overview from its manual" if overview
                    else "exact manual rows selected during vector outage" if use_manual
                    else "ReAct engine produced a candidate draft",
                )
            except (ModelTimeout, ModelUnavailable) as exc:
                self._record_tool_executions(trace, exc.tool_executions)
                timed_out = isinstance(exc, ModelTimeout)
                code = ErrorCode.MODEL_TIMEOUT if timed_out else ErrorCode.MODEL_UNAVAILABLE
                trace.finish(
                    generation_step, StepStatus.TIMEOUT if timed_out else StepStatus.FAILED,
                    "generation circuit open" if isinstance(exc.__cause__, CircuitOpen)
                    else ("model timed out" if timed_out else "model unavailable"), code,
                )
                degraded.append("model")
                token.checkpoint()
                if fallback is None or exc.tool_executions:
                    state.transition(RunStatus.FAILED)
                    return self._failure_result(run_id, state, trace, retrieval, degraded, code)
                draft = fallback
                step = trace.start(StepType.GENERATION, "recovering from model outage")
                trace.finish(step, StepStatus.SUCCEEDED, "exact manual rows selected")

            draft = replace(
                draft,
                content=format_user_visible_answer(
                    redact_internal_model_references(redact_local_source_paths(draft.content))
                ),
            )
            self._record_tool_executions(trace, draft.tool_executions)
            degraded.extend(call.tool_name for call in draft.tool_executions
                            if call.outcome is not ToolOutcome.SUCCEEDED)
            catalog_recommendation = bool(
                request.catalog_products
                and not needs_manual
                and is_catalog_recommendation_intent(request.user_text)
            )
            if draft.cited_chunk_ids:
                citation_hits = context_hits
            else:
                claim_evidence = select_claim_evidence(
                    grounded_query,
                    draft.content,
                    context_hits,
                    limit=citation_limit,
                )
                claim_binding_supported = all(
                    bool(claim.hits)
                    for claim in claim_evidence
                    if claim_requires_binding(claim.claim)
                )
                has_model_scoped_evidence = any(
                    _known_model_in_hit(hit) for hit in context_hits
                )
                citation_hits = _flatten_claim_evidence(
                    claim_evidence,
                    limit=citation_limit,
                )
                # Legacy/general documents may not carry model metadata.  In
                # that case there is no safe identity boundary to enforce;
                # retain the old selector rather than rejecting otherwise
                # valid generic answers.  Model-scoped evidence always uses
                # the stricter claim-level path above.
                if not citation_hits and not has_model_scoped_evidence:
                    citation_hits = select_citation_hits(
                        grounded_query,
                        draft.content,
                        context_hits,
                        limit=citation_limit,
                    )
                if not has_model_scoped_evidence:
                    claim_binding_supported = True
            if draft.cited_chunk_ids:
                claim_binding_supported = True
            citations = self._citations.build(
                citation_hits,
                selected_chunk_ids=draft.cited_chunk_ids,
                limit=citation_limit,
            )
            validation = self._citations.validate(citations, [hit.chunk for hit in context_hits])
            policy_step = trace.start(StepType.POLICY, "checking deterministic release policy")
            final_decision = self._policy.decide(
                PolicyInput(
                    confidence=retrieval.confidence,
                    has_evidence=bool(context_hits),
                    citations_valid=bool(citations) and validation.valid,
                    evidence_reliable=(
                        (evidence_assessment.supported or use_manual) and claim_binding_supported
                    ),
                    knowledge_boundary_unsupported=(
                        evidence_assessment.knowledge_boundary_unsupported
                    ),
                    high_risk=high_risk,
                    safety_or_repair_claim=sensitive_claim,
                    warranty_claim=warranty_claim,
                    missing_required_fields=missing_required_fields,
                    conflicting_sources=retrieval.conflicting_sources,
                    prompt_injection=False,
                    user_requested_human=request.user_requested_human,
                    tool_executions=draft.tool_executions,
                )
            )
            # A successful catalog MCP lookup is authoritative for product
            # selection.  A model may answer this intent in natural language
            # without repeating a SKU, which makes ordinary claim-level RAG
            # binding produce an empty citation set and a false refusal.  In
            # that narrow case, fall back to a deterministic answer generated
            # from the same records used for the product cards.  Other intents
            # keep the strict evidence gate unchanged.
            catalog_hits = tuple(
                hit
                for hit in context_hits
                if str(hit.chunk.metadata.get("product_id", "")).strip()
            )
            if (
                catalog_recommendation
                and catalog_hits
                and final_decision.action is PolicyAction.REFUSE
                and all(reason.value == "low_confidence" for reason in final_decision.reasons)
            ):
                draft = replace(
                    draft,
                    content=format_catalog_recommendations(
                        request.catalog_products, budget_max=budget_max, query=selection
                    ),
                )
                citation_hits = catalog_hits[:citation_limit]
                citations = self._citations.build(
                    citation_hits,
                    limit=citation_limit,
                )
                validation = self._citations.validate(
                    citations,
                    [hit.chunk for hit in context_hits],
                )
                final_decision = self._policy.decide(
                    PolicyInput(
                        confidence=max(retrieval.confidence, 0.98),
                        has_evidence=True,
                        citations_valid=bool(citations) and validation.valid,
                        evidence_reliable=True,
                        knowledge_boundary_unsupported=False,
                        high_risk=high_risk,
                        safety_or_repair_claim=sensitive_claim,
                        warranty_claim=warranty_claim,
                        missing_required_fields=missing_required_fields,
                        conflicting_sources=retrieval.conflicting_sources,
                        prompt_injection=False,
                        user_requested_human=request.user_requested_human,
                        tool_executions=draft.tool_executions,
                    )
                )
            if (
                request.mode is ConversationMode.CHAT
                and pet_fit_followup(request.user_text)
                and len(pet_models := _requested_models(grounded_query)) == 1
                and pet_models[0] in ("X9-OBSIDIAN", "X9-COMB")
                and final_decision.action is PolicyAction.REFUSE
                and final_decision.reasons
                and all(reason.value == "low_confidence" for reason in final_decision.reasons)
                and evidence_assessment.supported
                and not (
                    high_risk or sensitive_claim or warranty_claim or missing_required_fields
                    or user_injection or retrieved_injection or retrieval.conflicting_sources
                    or evidence_assessment.knowledge_boundary_unsupported
                    or request.user_requested_human or draft.tool_executions
                )
            ):
                pet_model = pet_models[0]
                primary = pet_fit_evidence(pet_model, context_hits)
                if primary:
                    other = "X9-COMB" if pet_model == "X9-OBSIDIAN" else "X9-OBSIDIAN"
                    secondary = pet_fit_evidence(other, retrieval.hits)
                    if secondary is None:
                        extra = await self._retrieve(
                            f"{other} 宠物毛发 适用场景", trace, degraded
                        )
                        if (
                            extra.confidence >= self._config.confidence_threshold
                            and not extra.conflicting_sources
                        ):
                            secondary = pet_fit_evidence(other, extra.hits)
                    if secondary and scan_retrieved_content((secondary,), self._detector):
                        secondary = None
                    selected_hits = (primary, secondary) if secondary else (primary,)
                    fit_citations = self._citations.build(selected_hits, limit=len(selected_hits))
                    fit_validation = self._citations.validate(
                        fit_citations, [hit.chunk for hit in selected_hits]
                    )
                    fit_decision = self._policy.decide(
                        PolicyInput(
                            confidence=retrieval.confidence,
                            has_evidence=True,
                            citations_valid=len(fit_citations) == len(selected_hits) and fit_validation.valid,
                            evidence_reliable=True,
                        )
                    )
                    if fit_decision.action is PolicyAction.PUBLISH:
                        draft = replace(draft, content=pet_fit_answer(pet_model, secondary is not None))
                        citations = fit_citations
                        final_decision = fit_decision
            # A failed generated paraphrase does not imply that the selected
            # manual lacks an answer. For a resolved product follow-up only,
            # fall back to an exact, relevant source passage. Keep every
            # existing safety/tool/conflict gate; never publish the bad draft.
            if (
                request.mode is ConversationMode.CHAT
                and plan is not None
                and len(plan.skills) <= 1
                and grounded_query != request.user_text
                and evidence_assessment.supported
                and final_decision.action is PolicyAction.REFUSE
                and final_decision.reasons
                and all(reason.value == "low_confidence" for reason in final_decision.reasons)
                and not draft.tool_executions
            ):
                extractive_hits = select_extractive_followup_hits(grounded_query, context_hits)
                if extractive_hits:
                    extractive_citations = self._citations.build(extractive_hits, limit=1)
                    extractive_validation = self._citations.validate(
                        extractive_citations, [hit.chunk for hit in extractive_hits]
                    )
                    extractive_decision = self._policy.decide(
                        PolicyInput(
                            confidence=retrieval.confidence,
                            has_evidence=True,
                            citations_valid=(
                                bool(extractive_citations) and extractive_validation.valid
                            ),
                            evidence_reliable=True,
                            knowledge_boundary_unsupported=evidence_assessment.knowledge_boundary_unsupported,
                            high_risk=high_risk,
                            safety_or_repair_claim=sensitive_claim,
                            warranty_claim=warranty_claim,
                            missing_required_fields=missing_required_fields,
                            conflicting_sources=retrieval.conflicting_sources,
                            prompt_injection=False,
                            user_requested_human=request.user_requested_human,
                        )
                    )
                    if extractive_decision.action is PolicyAction.PUBLISH:
                        passage = extractive_hits[0].chunk.content
                        if "正文：\n" in passage:
                            passage = passage.split("正文：\n", 1)[1]
                        passage = plan.scene_answer(extractive_hits[0]) or (
                            f"{extractive_hits[0].chunk.metadata['model']} 使用说明：\n\n{passage}"
                        )
                        draft = replace(
                            draft,
                            content=format_user_visible_answer(
                                redact_internal_model_references(redact_local_source_paths(passage))
                            ),
                        )
                        citations = extractive_citations
                        final_decision = extractive_decision
            if (
                budget_max is not None and final_decision.action is PolicyAction.PUBLISH
                and is_catalog_recommendation_intent(selection)
                and not set(_requested_models(draft.content)).issubset(
                    p.model.upper() for p in request.catalog_products
                )
            ):
                # A mixed support/selection answer may have used non-catalog evidence.
                # Never emit a model or citation that cannot be checked against the cap.
                final_decision = PolicyDecision(
                    action=PolicyAction.REFUSE, reasons=(), confidence=0.0,
                    public_content="暂时无法确认这些机型符合你的预算，请先核对目录参考价。",
                )
            release = self._draft_gate.release(draft.content, final_decision)
            if final_decision.action is PolicyAction.WITHHOLD_FOR_REVIEW:
                state.transition(RunStatus.NEEDS_REVIEW)
                trace.finish(
                    policy_step,
                    StepStatus.WAITING,
                    "candidate withheld for reviewer decision",
                    ErrorCode.REVIEW_REQUIRED,
                )
            else:
                state.transition(RunStatus.COMPLETED)
                trace.finish(
                    policy_step,
                    StepStatus.SUCCEEDED,
                    (
                        "safe refusal selected: "
                        + ",".join(reason.value for reason in final_decision.reasons)
                        + f" evidence={evidence_assessment.reason}"
                        + f" claim_binding={claim_binding_supported}"
                        + f" citations_valid={bool(citations) and validation.valid}"
                    ) if final_decision.action is PolicyAction.REFUSE
                    else "candidate passed deterministic release policy",
                )
            memory_warning = await self._extract_memory(request)
            review_id = str(uuid4()) if release.withheld else None
            return AgentRunResult(
                run_id=run_id,
                status=state.status,
                public_content=release.public_content,
                candidate_content=release.candidate_content,
                citations=() if final_decision.action is PolicyAction.REFUSE else citations,
                trace=trace.snapshot(),
                confidence=retrieval.confidence,
                confidence_threshold=self._config.confidence_threshold,
                review_reasons=final_decision.reasons,
                degraded_dependencies=tuple(dict.fromkeys(degraded)),
                memory_warning=memory_warning,
                error_code=(ErrorCode.REVIEW_REQUIRED if release.withheld else None),
                model_name=draft.model_name,
                retrieval_strategy=retrieval.strategy,
                review_id=review_id,
            )
        except asyncio.CancelledError:
            trace.cancel_open_steps()
            if state.status is RunStatus.RUNNING:
                state.transition(RunStatus.CANCELLED)
            return AgentRunResult(
                run_id=run_id,
                status=RunStatus.CANCELLED,
                public_content="",
                candidate_content=None,
                citations=(),
                trace=trace.snapshot(),
                confidence=0.0,
                confidence_threshold=self._config.confidence_threshold,
                degraded_dependencies=tuple(dict.fromkeys(degraded)),
                error_code=ErrorCode.CANCELLED,
            )
        except Exception:
            logger.exception("agent runtime failed", extra={"error_code": "INTERNAL_ERROR"})
            trace.cancel_open_steps()
            if state.status is RunStatus.RUNNING:
                state.transition(RunStatus.FAILED)
            return AgentRunResult(
                run_id=run_id,
                status=RunStatus.FAILED,
                public_content="",
                candidate_content=None,
                citations=(),
                trace=trace.snapshot(),
                confidence=0.0,
                confidence_threshold=self._config.confidence_threshold,
                degraded_dependencies=tuple(dict.fromkeys(degraded)),
                error_code=ErrorCode.INTERNAL_ERROR,
            )
        finally:
            if "context_token" in locals():
                reset_request_context(context_token)

    async def _generate(
        self, request: AgentModelRequest, token: CancellationToken, on_token: TokenSink | None
    ) -> ModelDraft:
        if on_token is not None and self.supports_token_streaming:
            generate = self._react_engine.generate(request, token, on_token=on_token)
        else:
            generate = self._react_engine.generate(request, token)
        task = asyncio.create_task(generate)
        cancelled = asyncio.create_task(token.wait_cancelled())
        try:
            done, _ = await asyncio.wait(
                {task, cancelled}, timeout=self._config.generation_timeout_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
            token.checkpoint()
            if task not in done:
                raise ModelTimeout("model deadline exceeded")
            return task.result()
        finally:
            task.cancel()
            cancelled.cancel()
            await asyncio.gather(task, cancelled, return_exceptions=True)

    async def _prepare_memory(
        self,
        request: AgentRequest,
        trace: TraceRecorder,
        degraded: list[str],
    ) -> MemoryContext:
        step = trace.start(StepType.CONTEXT, "preparing window, summary, and sourced facts")
        try:
            context = await self._memory.build_context(request.session_id, request.subject_id)
            trace.finish(
                step,
                StepStatus.SUCCEEDED,
                (
                    f"context prepared: window={len(context.window)}, "
                    f"facts={len(context.facts)}, "
                    f"summary={'yes' if context.summary else 'no'}"
                ),
            )
            return context
        except Exception:
            logger.warning("memory context degraded", exc_info=True, extra={"component": "memory"})
            degraded.append("memory")
            trace.finish(
                step,
                StepStatus.FAILED,
                "memory unavailable; continued with empty context",
            )
            return await NullMemoryCoordinator().build_context(
                request.session_id, request.subject_id
            )

    async def _retrieve(
        self,
        query: str,
        trace: TraceRecorder,
        degraded: list[str],
    ) -> RetrievalResult:
        step = trace.start(
            StepType.RETRIEVAL,
            "running vector and keyword retrieval with fusion",
        )
        try:
            async with asyncio.timeout(self._config.retrieval_timeout_seconds):
                result = await self._retriever.retrieve(query)
            degraded.extend(result.degraded_dependencies)
            trace.finish(
                step,
                StepStatus.SUCCEEDED,
                (
                    f"retrieval completed: hits={len(result.hits)}, "
                    f"confidence={result.confidence:.3f}, "
                    f"degraded={','.join(result.degraded_dependencies) or 'none'}"
                    + (f" intent={','.join(result.intent_topics)}" if result.intent_topics else "")
                ),
            )
            return result
        except (RetrievalUnavailable, TimeoutError, ConnectionError) as exc:
            degraded.extend(("vector_store", "keyword_index"))
            trace.finish(
                step,
                StepStatus.TIMEOUT if isinstance(exc, TimeoutError) else StepStatus.FAILED,
                "retrieval unavailable; applying no-evidence degradation",
                ErrorCode.RETRIEVAL_FAILED,
            )
            return RetrievalResult(
                hits=(),
                confidence=0.0,
                degraded_dependencies=(
                    "vector_store",
                    "keyword_index",
                ),
            )

    async def _finalize_without_model(
        self,
        *,
        request: AgentRequest,
        run_id: str,
        state: RunStateMachine,
        trace: TraceRecorder,
        retrieval: RetrievalResult,
        decision: PolicyDecision,
        candidate: str,
        citations: Sequence[Citation],
        degraded: list[str],
    ) -> AgentRunResult:
        step = trace.start(StepType.POLICY, "applying deterministic pre-generation policy")
        if (decision.action is PolicyAction.REFUSE and not retrieval.hits
                and "vector_store" in degraded and "keyword_index" in degraded):
            decision = replace(
                decision,
                public_content="暂时无法查询产品资料，请稍后再试。你不需要重新提供已经说过的型号。",
            )
        release = self._draft_gate.release(candidate, decision)
        if decision.action is PolicyAction.WITHHOLD_FOR_REVIEW:
            state.transition(RunStatus.NEEDS_REVIEW)
            trace.finish(
                step,
                StepStatus.WAITING,
                "generation blocked and draft withheld for review",
                ErrorCode.REVIEW_REQUIRED,
            )
        else:
            state.transition(RunStatus.COMPLETED)
            trace.finish(
                step,
                StepStatus.SUCCEEDED,
                "safe no-evidence refusal selected: "
                + ",".join(reason.value for reason in decision.reasons),
            )
        memory_warning = await self._extract_memory(request)
        review_id = str(uuid4()) if release.withheld else None
        return AgentRunResult(
            run_id=run_id,
            status=state.status,
            public_content=release.public_content,
            candidate_content=release.candidate_content,
            # A refusal/review card must not present low-confidence or
            # unrelated search hits as if they supported the visible answer.
            # The full retrieval trace remains available to the operator.
            citations=(),
            trace=trace.snapshot(),
            confidence=retrieval.confidence,
            confidence_threshold=self._config.confidence_threshold,
            review_reasons=decision.reasons,
            degraded_dependencies=tuple(dict.fromkeys(degraded)),
            memory_warning=memory_warning,
            error_code=(ErrorCode.REVIEW_REQUIRED if release.withheld else None),
            retrieval_strategy=retrieval.strategy,
            review_id=review_id,
        )

    async def _extract_memory(self, request: AgentRequest) -> str | None:
        try:
            return await self._memory.extract_best_effort(
                request.subject_id,
                ConversationMessage(
                    message_id=request.user_message_id,
                    role="user",
                    content=request.user_text,
                    created_at=utc_now(),
                ),
            )
        except Exception:
            logger.warning(
                "memory extraction degraded", exc_info=True, extra={"component": "memory"}
            )
            # Extraction is explicitly best-effort and cannot turn a valid
            # answer into an internal failure.
            return "memory_extraction_degraded"

    def _record_tool_executions(
        self, trace: TraceRecorder, executions: Sequence[ToolExecution]
    ) -> None:
        for execution in executions:
            trace.record_tool(execution)

    def _failure_result(
        self,
        run_id: str,
        state: RunStateMachine,
        trace: TraceRecorder,
        retrieval: RetrievalResult,
        degraded: list[str],
        error_code: ErrorCode,
    ) -> AgentRunResult:
        return AgentRunResult(
            run_id=run_id,
            status=state.status,
            public_content="",
            candidate_content=None,
            citations=(),
            trace=trace.snapshot(),
            confidence=retrieval.confidence,
            confidence_threshold=self._config.confidence_threshold,
            degraded_dependencies=tuple(dict.fromkeys(degraded)),
            error_code=error_code,
            retrieval_strategy=retrieval.strategy,
        )


def _with_report_evidence(retrieval: RetrievalResult, request: AgentRequest) -> RetrievalResult:
    """Treat a completed report preflight as grounded, traceable evidence."""
    document_id = str(uuid5(NAMESPACE_URL, "agent://external-usage-records"))
    month = request.report_scope.start_at.strftime("%Y-%m") if request.report_scope else "unknown"
    chunk = Chunk(
        document_id=document_id,
        document_version=month,
        chunk_id=f"{document_id}:{request.subject_id}:{month}",
        title="External monthly usage record",
        source="file://data/external/records.csv",
        content=request.report_context or "",
        document_type=DocumentType.TABLE,
    )
    evidence = SearchHit(
        chunk=chunk,
        vector_score=None,
        keyword_score=1.0,
        fused_score=1.0,
        rerank_score=1.0,
    )
    return RetrievalResult(
        hits=(evidence, *retrieval.hits),
        confidence=max(retrieval.confidence, 0.95),
        strategy=f"{retrieval.strategy}+external-report-preflight",
        degraded_dependencies=retrieval.degraded_dependencies,
        conflicting_sources=retrieval.conflicting_sources,
    )


def _with_catalog_evidence(
    retrieval: RetrievalResult,
    products: Sequence[CatalogProduct],
) -> RetrievalResult:
    """Promote MCP catalog results to traceable, high-confidence evidence.

    Recommendation cards and answer grounding must share one source of truth.
    The MCP response is already curated and read-only, so representing each
    returned product as a normal ``SearchHit`` lets the existing citation and
    release policy handle it without a second retrieval implementation.
    """
    unique: dict[str, CatalogProduct] = {}
    for product in products:
        if product.product_id and product.product_id not in unique:
            unique[product.product_id] = product
    if not unique:
        return retrieval

    document_id = str(uuid5(NAMESPACE_URL, "zenmop://robot-catalog"))
    hits: list[SearchHit] = []
    for product in unique.values():
        details = [
            f"型号：{product.name}（{product.model}）",
            f"参考价格：{product.price} 元" if product.price > 0 else "",
            f"主要特点：{'、'.join(product.highlights)}" if product.highlights else "",
            f"适用场景：{'、'.join(product.recommended_for)}" if product.recommended_for else "",
            f"颜色：{'、'.join(product.colors)}" if product.colors else "",
        ]
        content = "\n".join(line for line in details if line)
        chunk = Chunk(
            document_id=document_id,
            document_version="catalog-v1",
            chunk_id=f"{document_id}:{product.product_id}",
            title=product.name,
            source="kb://zenmop/robot-catalog",
            content=content,
            document_type=DocumentType.MARKDOWN,
            metadata={"product_id": product.product_id, "model": product.model},
        )
        hits.append(
            SearchHit(
                chunk=chunk,
                vector_score=None,
                keyword_score=1.0,
                fused_score=0.98,
                rerank_score=0.98,
            )
        )
    return RetrievalResult(
        hits=tuple(hits) + retrieval.hits,
        confidence=max(retrieval.confidence, 0.98),
        strategy=f"{retrieval.strategy}+catalog-mcp",
        intent_topics=retrieval.intent_topics,
        degraded_dependencies=retrieval.degraded_dependencies,
        conflicting_sources=retrieval.conflicting_sources,
    )


def _flatten_claim_evidence(
    claims: Sequence[object],
    *,
    limit: int,
) -> tuple[SearchHit, ...]:
    """Build a de-duplicated citation candidate list in claim order."""

    selected: list[SearchHit] = []
    seen: set[str] = set()
    for claim in claims:
        for hit in getattr(claim, "hits", ()):
            if hit.chunk.chunk_id in seen:
                continue
            seen.add(hit.chunk.chunk_id)
            selected.append(hit)
            if len(selected) >= limit:
                return tuple(selected)
    return tuple(selected)


def _known_model_in_hit(hit: SearchHit) -> bool:
    identity = " ".join(
        (
            str(hit.chunk.metadata.get("model", "")),
            str(hit.chunk.metadata.get("product_id", "")),
            hit.chunk.title,
            hit.chunk.content,
        )
    ).casefold().replace("-", "").replace("_", "")
    return any(
        alias.casefold().replace("-", "").replace("_", "") in identity
        for alias in (
            "s8-luna",
            "s8 luna",
            "皓月",
            "s8-air",
            "s8 air",
            "轻羽",
            "x9-obsidian",
            "x9 obsidian",
            "曜石",
            "x9-edge",
            "x9 edge",
            "m6-terra",
            "m6 terra",
            "霞陶",
            "m6-mini",
            "m6 mini",
            "小径",
        )
    )
