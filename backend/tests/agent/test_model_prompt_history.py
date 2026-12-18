"""Keep the live message out of prompt history, without mutating the conversation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from backend.app.adapters.llm.fake import FakeReActEngine
from backend.app.adapters.llm.langchain_react import _model_input
from backend.app.adapters.memory.platform_runtime import PlatformMemoryRuntime
from backend.app.adapters.memory.repository import MemoryPlatformRepository
from backend.app.agent.contracts import (
    AgentModelRequest,
    AgentRequest,
    CatalogProduct,
    ConversationMessage,
    ConversationMode,
)
from backend.app.agent.runtime import AgentRuntime
from backend.app.mcp.robot_catalog_server import PRODUCTS
from backend.app.rag.models import RetrievalResult

QUESTION = "推荐一台适合木地板的扫地机器人"
OTHER = "我希望了解不同清洁场景"


class EmptySearch:
    async def retrieve(self, query: str) -> RetrievalResult:
        return RetrievalResult(hits=(), confidence=0.0)


@pytest.mark.parametrize(
    ("texts", "current_index"),
    [((QUESTION,), 0), ((QUESTION, QUESTION), 1), ((QUESTION, OTHER, QUESTION), 0)],
    ids=["live", "same-text-new-id", "retry-earlier-message"],
)
async def test_model_receives_only_prior_or_other_ids_without_editing_history(
    texts: tuple[str, ...], current_index: int
) -> None:
    repo = MemoryPlatformRepository()
    memory = PlatformMemoryRuntime(repo)
    model = FakeReActEngine()
    runtime = AgentRuntime(memory=memory, retriever=EmptySearch(), react_engine=model)
    now = datetime.now(UTC)
    async with repo.transaction() as tx:
        session = await tx.create_session("alice", "cart", now)
        users = []
        for index, text in enumerate(texts):
            user, _, _ = await tx.prepare_chat(
                owner_id="alice", session_id=session.id, content=text,
                original_user_message_id=None, session_title=None,
                now=now + timedelta(seconds=index),
            )
            users.append(user)
        current = users[current_index]
        if current_index < len(users) - 1:
            current, _, _ = await tx.prepare_chat(
                owner_id="alice", session_id=session.id, content=None,
                original_user_message_id=current.id, session_title=None,
                now=now + timedelta(seconds=len(users)),
            )
    await runtime.execute(AgentRequest(
        "req", str(session.id), "alice", str(current.id), current.content,
        catalog_products=tuple(
            CatalogProduct(p.product_id, p.model, p.name, p.price, p.highlights, p.recommended_for)
            for p in PRODUCTS
        ),
    ))
    request, = model.requests
    assert [m.message_id for m in request.short_term_messages] == [
        str(user.id) for user in users if user.id != current.id
    ]
    prompt = _model_input(request)
    assert prompt.count(QUESTION) == texts.count(QUESTION)
    assert ("本轮作答范围：" in prompt) is False
    unmodified = await memory.build_context(str(session.id), "alice")
    assert [m.message_id for m in unmodified.window] == [str(user.id) for user in users]


@pytest.mark.parametrize("resolved", [None, "", QUESTION])
def test_no_duplicate_scope_for_plain_question(resolved: str | None) -> None:
    prompt = _model_input(AgentModelRequest(
        run_id="run", mode=ConversationMode.CHAT, user_text=QUESTION,
        rendered_context="原始资料", short_term_messages=(), conversation_summary="摘要",
        long_term_facts=(), report_scope=None, resolved_user_text=resolved,
    ))
    assert prompt.count(QUESTION) == 1
    assert "短期窗口：无" in prompt and "会话摘要：摘要" in prompt and "原始资料" in prompt


def test_distinct_followup_scope_stays_separate_and_drops_stale_assistant_prose() -> None:
    now = datetime.now(UTC)
    prompt = _model_input(AgentModelRequest(
        run_id="run", mode=ConversationMode.CHAT, user_text="这一款呢？",
        rendered_context="产品目录",
        short_term_messages=(
            ConversationMessage("old-user", "user", "我想了解 M6", now),
            ConversationMessage("old-reply", "assistant", "旧回答", now),
        ),
        conversation_summary="旧摘要", long_term_facts=(), report_scope=None,
        resolved_user_text="M6-TERRA 适合什么地板？",
    ))
    assert "用户问题：这一款呢？" in prompt
    assert "本轮作答范围：M6-TERRA 适合什么地板？" in prompt
    assert "我想了解 M6" in prompt and "产品目录" in prompt
    assert "旧回答" not in prompt and "旧摘要" not in prompt
