from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from backend.app.adapters.llm.fake import FakeReActEngine
from backend.app.adapters.memory.platform_runtime import PlatformMemoryRuntime, _explicit_memory
from backend.app.adapters.memory.repository import MemoryPlatformRepository
from backend.app.agent.contracts import AgentRequest, ConversationMessage, MemoryType, RunStatus
from backend.app.agent.runtime import AgentRuntime
from backend.app.domain.records import MessageRecord
from backend.app.rag.models import RetrievalResult


@pytest.mark.asyncio
async def test_platform_memory_runtime_reads_history_and_persists_explicit_preference() -> None:
    repository = MemoryPlatformRepository()
    now = datetime.now(UTC)
    async with repository.transaction() as tx:
        session = await tx.create_session("subject-1", "memory", now)
        user, _, _ = await tx.prepare_chat(
            owner_id="subject-1",
            session_id=session.id,
            content="I prefer concise answers.",
            original_user_message_id=None,
            session_title=None,
            now=now,
        )
    runtime = PlatformMemoryRuntime(repository)

    await runtime.extract_best_effort(
        "subject-1",
        ConversationMessage(str(user.id), "user", user.content, now),
    )
    context = await runtime.build_context(str(session.id), "subject-1")

    assert any(message.content == "I prefer concise answers." for message in context.window)
    assert len(context.facts) == 1
    assert context.facts[0].memory_type.value == "preference"
    assert context.facts[0].source_message_id == str(user.id)


@pytest.mark.asyncio
async def test_platform_memory_runtime_persists_name_and_reads_it_on_next_turn() -> None:
    repository = MemoryPlatformRepository()
    now = datetime.now(UTC)
    async with repository.transaction() as tx:
        session = await tx.create_session("subject-1", "memory", now)
        user, _, _ = await tx.prepare_chat(
            owner_id="subject-1",
            session_id=session.id,
            content="我是小晚，请记住",
            original_user_message_id=None,
            session_title=None,
            now=now,
        )

    # Do not call extract_best_effort here: this verifies that a previously
    # stored introduction is repaired when the next turn builds context.
    runtime = PlatformMemoryRuntime(repository)
    context = await runtime.build_context(str(session.id), "subject-1")

    assert [fact.content for fact in context.facts] == ["我的名字是小晚"]


@pytest.mark.asyncio
async def test_platform_memory_runtime_deactivates_legacy_mis_extracted_name() -> None:
    repository = MemoryPlatformRepository()
    now = datetime.now(UTC)
    async with repository.transaction() as tx:
        session = await tx.create_session("subject-1", "memory", now)
        message_id = uuid4()
        repository.messages[message_id] = MessageRecord(
            message_id,
            session.id,
            "subject-1",
            "user",
            "completed",
            "我是小晚",
            None,
            None,
            [],
            now,
            now,
        )
        await tx.create_memory(
            "subject-1",
            memory_type="user_fact",
            content="我的名字是谁",
            confidence=0.9,
            source_message_id=message_id,
            now=now,
        )

    context = await PlatformMemoryRuntime(repository).build_context(str(session.id), "subject-1")
    assert [fact.content for fact in context.facts] == ["我的名字是小晚"]


@pytest.mark.asyncio
async def test_platform_memory_runtime_deactivates_interrogative_name_fact() -> None:
    repository = MemoryPlatformRepository()
    now = datetime.now(UTC)
    async with repository.transaction() as tx:
        session = await tx.create_session("subject-1", "memory", now)
        question_id = uuid4()
        repository.messages[question_id] = MessageRecord(
            question_id,
            session.id,
            "subject-1",
            "user",
            "completed",
            "我叫什么名字？",
            None,
            None,
            [],
            now,
            now,
        )
        await tx.create_memory(
            "subject-1",
            memory_type="user_fact",
            content="我的名字是什么名字",
            confidence=0.9,
            source_message_id=question_id,
            now=now,
        )

    context = await PlatformMemoryRuntime(repository).build_context(str(session.id), "subject-1")

    assert context.facts == ()
    assert next(iter(repository.memories.values())).status == "inactive"


@pytest.mark.asyncio
async def test_question_cannot_pollute_name_and_older_question_fact_is_deactivated() -> None:
    repository = MemoryPlatformRepository()
    now = datetime.now(UTC)
    async with repository.transaction() as tx:
        session = await tx.create_session("subject-1", "memory", now)
        question, _, _ = await tx.prepare_chat(
            owner_id="subject-1", session_id=session.id, content="我是小明吗",
            original_user_message_id=None, session_title=None, now=now,
        )
        old = await tx.create_memory(
            "subject-1", memory_type="user_fact", content="我的名字是小明吗",
            confidence=.9, source_message_id=question.id, now=now,
        )
        introduction, _, _ = await tx.prepare_chat(
            owner_id="subject-1", session_id=session.id, content="我是小晚，你是谁",
            original_user_message_id=None, session_title=None, now=now + timedelta(seconds=1),
        )
        await tx.create_memory(
            "subject-1", memory_type="user_fact", content="我的名字是小晚",
            confidence=.9, source_message_id=introduction.id, now=now + timedelta(seconds=1),
        )

    runtime = PlatformMemoryRuntime(repository)
    context = await runtime.build_context(str(session.id), "subject-1")
    assert [fact.content for fact in context.facts] == ["我的名字是小晚"]
    assert repository.memories[old.id].status == "inactive"
    await runtime.extract_best_effort(
        "subject-1", ConversationMessage(str(question.id), "user", "我是小明吗", now)
    )
    restored = await runtime.build_context(str(session.id), "subject-1")
    assert [fact.content for fact in restored.facts] == ["我的名字是小晚"]


@pytest.mark.asyncio
async def test_platform_memory_runtime_persists_older_turn_summary_and_keeps_last_eight() -> None:
    repository = MemoryPlatformRepository()
    now = datetime.now(UTC)
    async with repository.transaction() as tx:
        session = await tx.create_session("subject-1", "memory", now)
        for index in range(12):
            message_id = uuid4()
            created_at = now + timedelta(seconds=index)
            repository.messages[message_id] = MessageRecord(
                message_id,
                session.id,
                "subject-1",
                "user" if index % 2 == 0 else "assistant",
                "completed",
                f"turn {index}",
                None,
                None,
                [],
                created_at,
                created_at,
            )

    first_runtime = PlatformMemoryRuntime(repository)
    first_context = await first_runtime.build_context(str(session.id), "subject-1")
    assert [message.content for message in first_context.window] == [
        f"turn {index}" for index in range(4, 12)
    ]
    assert first_context.summary is not None
    assert "turn 0" in first_context.summary
    assert "turn 3" in first_context.summary
    assert "turn 4" not in first_context.summary

    second_runtime = PlatformMemoryRuntime(repository)
    restored_context = await second_runtime.build_context(str(session.id), "subject-1")
    assert restored_context.summary == first_context.summary

    next_message_id = uuid4()
    next_created_at = now + timedelta(seconds=12)
    repository.messages[next_message_id] = MessageRecord(
        next_message_id,
        session.id,
        "subject-1",
        "user",
        "completed",
        "turn 12",
        None,
        None,
        [],
        next_created_at,
        next_created_at,
    )
    advanced_context = await second_runtime.build_context(str(session.id), "subject-1")
    assert [message.content for message in advanced_context.window] == [
        f"turn {index}" for index in range(5, 13)
    ]
    assert advanced_context.summary is not None
    assert "turn 4" in advanced_context.summary


@pytest.mark.asyncio
async def test_platform_memory_runtime_upserts_preferences_and_ignores_sensitive_facts() -> None:
    repository = MemoryPlatformRepository()
    now = datetime.now(UTC)
    async with repository.transaction() as tx:
        session = await tx.create_session("subject-1", "memory", now)
        messages = []
        for index, content in enumerate(
            (
                "I prefer concise answers.",
                "  i PREFER   concise answers. ",
                "My device is Model-A.",
                "My password is never-store-this.",
            )
        ):
            message_id = uuid4()
            created_at = now + timedelta(seconds=index)
            message = MessageRecord(
                message_id,
                session.id,
                "subject-1",
                "user",
                "completed",
                content,
                None,
                None,
                [],
                created_at,
                created_at,
            )
            repository.messages[message_id] = message
            messages.append(message)

    runtime = PlatformMemoryRuntime(repository)
    for message in messages:
        await runtime.extract_best_effort(
            "subject-1",
            ConversationMessage(str(message.id), message.role, message.content, message.created_at),
        )
    context = await runtime.build_context(str(session.id), "subject-1")
    assert [(fact.memory_type.value, fact.content) for fact in context.facts] == [
        ("user_fact", "My device is Model-A."),
        ("preference", "I prefer concise answers."),
    ]


@pytest.mark.asyncio
async def test_explicit_correction_replaces_same_slot_but_keeps_other_preferences() -> None:
    repository = MemoryPlatformRepository()
    runtime = PlatformMemoryRuntime(repository)
    now = datetime.now(UTC)
    async with repository.transaction() as tx:
        session = await tx.create_session("subject-1", "memory", now)
    statements = (
        "我喜欢白色的扫地机器人",
        "我喜欢静音的扫地机器人",
        "现在我喜欢绿色的扫地机器人",
    )
    ids = []
    for index, content in enumerate(statements):
        async with repository.transaction() as tx:
            message, _, _ = await tx.prepare_chat(
                owner_id="subject-1", session_id=session.id, content=content,
                original_user_message_id=None, session_title=None,
                now=now + timedelta(seconds=index),
            )
        ids.append(message.id)
        assert await runtime.remember_statement(
            "subject-1", ConversationMessage(str(message.id), "user", content, now)
        ) is not None
    context = await runtime.build_context(str(session.id), "subject-1")
    assert {fact.content for fact in context.facts} == {
        "我喜欢绿色的扫地机器人", "我喜欢静音的扫地机器人"
    }
    old_memory = next(m for m in repository.memories.values() if m.source_message_id == ids[0])
    assert old_memory.status == "inactive"
    active_ids = {m.source_message_id for m in repository.memories.values() if m.status == "active"}
    assert active_ids == set(ids[1:])
    assert (await runtime.build_context(str(session.id), "subject-2")).facts == ()


@pytest.mark.asyncio
async def test_questions_and_uncertain_statements_do_not_overwrite_memory() -> None:
    repository = MemoryPlatformRepository()
    runtime = PlatformMemoryRuntime(repository)
    now = datetime.now(UTC)
    async with repository.transaction() as tx:
        session = await tx.create_session("subject-1", "memory", now)
    for content in (
        "我喜欢白色的扫地机器人",
        "我喜欢绿色的扫地机器人吗？",
        "我可能喜欢黑色的扫地机器人",
        "我不喜欢白色的扫地机器人",
    ):
        async with repository.transaction() as tx:
            message, _, _ = await tx.prepare_chat(
                owner_id="subject-1", session_id=session.id, content=content,
                original_user_message_id=None, session_title=None, now=now,
            )
        await runtime.extract_best_effort(
            "subject-1", ConversationMessage(str(message.id), "user", content, now)
        )
    context = await runtime.build_context(str(session.id), "subject-1")
    assert [fact.content for fact in context.facts] == ["我喜欢白色的扫地机器人"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "statements,query,expected,obsolete",
    [
        (("我喜欢白色的扫地机器人", "现在我喜欢绿色的扫地机器人"), "我的偏好是什么？", "绿色", "白色"),
        (("我叫小晚", "我改名了现在叫做小霞"), "我现在叫什么？", "小霞", "小晚"),
        (("我叫小晚", "我改名了，现在我叫小霞。"), "我叫什么名字？", "小霞", "小晚"),
    ],
)
async def test_correction_is_confirmed_without_rag_then_recalled_in_next_turn(
    statements: tuple[str, str], query: str, expected: str, obsolete: str
) -> None:
    class Retriever:
        calls = 0

        async def retrieve(self, query: str) -> RetrievalResult:
            self.calls += 1
            return RetrievalResult(hits=(), confidence=0.0)

    repository = MemoryPlatformRepository()
    retriever = Retriever()
    memory = PlatformMemoryRuntime(repository)
    runtime = AgentRuntime(react_engine=FakeReActEngine(), retriever=retriever, memory=memory)
    now = datetime.now(UTC)
    async with repository.transaction() as tx:
        session = await tx.create_session("subject-1", "memory", now)
    for index, content in enumerate(statements):
        async with repository.transaction() as tx:
            message, _, _ = await tx.prepare_chat(
                owner_id="subject-1", session_id=session.id, content=content,
                original_user_message_id=None, session_title=None,
                now=now + timedelta(seconds=index),
            )
        result = await runtime.execute(AgentRequest(
            request_id=f"request-{index}", session_id=str(session.id),
            subject_id="subject-1", user_message_id=str(message.id), user_text=content,
        ))
        assert result.status is RunStatus.COMPLETED
        assert "记住了" in result.public_content
        assert result.citations == ()
    assert retriever.calls == 0
    async with repository.transaction() as tx:
        question, _, _ = await tx.prepare_chat(
            owner_id="subject-1", session_id=session.id, content=query,
            original_user_message_id=None, session_title=None, now=now + timedelta(seconds=3),
        )
    answer = await runtime.execute(AgentRequest(
        request_id="request-recall", session_id=str(session.id),
        subject_id="subject-1", user_message_id=str(question.id), user_text=question.content,
    ))
    assert expected in answer.public_content
    assert obsolete not in answer.public_content
    assert retriever.calls == 0
    async with repository.transaction() as tx:
        fresh = await tx.create_session("subject-1", "fresh", now)
        other = await tx.create_session("subject-2", "other", now)
    recalled = await memory.build_context(str(fresh.id), "subject-1")
    assert any(expected in fact.content for fact in recalled.facts)
    assert all(obsolete not in fact.content for fact in recalled.facts)
    assert not (await memory.build_context(str(other.id), "subject-2")).facts


@pytest.mark.parametrize(
    "statement",
    (
        "现在我喜欢绿色的扫地机器人",
        "更正一下，现在我更喜欢绿色的扫地机器人",
        "我之前喜欢白色，现在喜欢绿色的扫地机器人",
        "请记住，我现在喜欢绿色的扫地机器人",
    ),
)
def test_varied_explicit_corrections_share_one_normalized_fact(statement: str) -> None:
    assert _explicit_memory(statement) == (
        MemoryType.PREFERENCE, "我喜欢绿色的扫地机器人"
    )


@pytest.mark.parametrize("text", ["我现在叫做小霞", "我改名为小霞", "以后请叫我小霞", "我叫做小霞"])
def test_explicit_new_name(text: str) -> None:
    assert _explicit_memory(text) == (MemoryType.USER_FACT, "我的名字是小霞")


@pytest.mark.parametrize(
    "text", ["我改名了", "我改名了现在叫什么", "我改名了现在叫做小霞吗？",
             "我想改名为小霞", "我的机器人改名叫小霞", "别记住我改名为小霞", "叫我起床"]
)
def test_ambiguous_rename_does_not_replace_name(text: str) -> None:
    assert _explicit_memory(text) is None
