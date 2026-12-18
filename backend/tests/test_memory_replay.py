"""Persistence regressions: a chat message is not consent to replay a removed fact."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.app.adapters.memory.platform_runtime import PlatformMemoryRuntime
from backend.app.adapters.memory.repository import MemoryPlatformRepository
from backend.app.adapters.sql.models import Base
from backend.app.adapters.sql.repository import SqlPlatformRepository
from backend.app.agent.contracts import ConversationMessage
from backend.app.agent.runtime import answer_memory_intent
from backend.app.repositories.ports import PlatformRepository

OWNER = "alice"


@pytest.fixture(params=("memory", "sqlite"))
async def repository(request: pytest.FixtureRequest) -> AsyncIterator[PlatformRepository]:
    if request.param == "memory":
        yield MemoryPlatformRepository()
        return
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        yield SqlPlatformRepository(
            async_sessionmaker(engine, expire_on_commit=False, autoflush=False), engine
        )
    finally:
        await engine.dispose()


async def _message(
    repo: PlatformRepository, text: str, now: datetime, owner: str = OWNER
) -> tuple[str, ConversationMessage]:
    async with repo.transaction() as tx:
        session = await tx.create_session(owner, "history", now)
        user, _, _ = await tx.prepare_chat(
            owner_id=owner, session_id=session.id, content=text,
            original_user_message_id=None, session_title=None, now=now,
        )
    return str(session.id), ConversationMessage(str(user.id), "user", text, now)


async def test_device_help_is_not_a_new_profile_value(repository: PlatformRepository) -> None:
    runtime = PlatformMemoryRuntime(repository)
    now = datetime.now(UTC)
    for text in ("我家有两只猫", "我的型号是X9-EDGE，怎么清洗", "我使用的型号是什么"):
        session, source = await _message(repository, text, now)
        confirmation = await runtime.remember_statement(OWNER, source)
        if text != "我家有两只猫":
            assert confirmation is None
        await runtime.extract_best_effort(OWNER, source)
    context = await runtime.build_context(session, OWNER)
    assert {f.content for f in context.facts} == {"我家养了两只猫", "我的型号是X9-EDGE"}
    for query in ("我的设备是什么型号？", "你还记得我用哪款扫地机器人吗？", "我用的是S8-AIR吗？"):
        answer = answer_memory_intent(query, context)
        assert answer and "X9-EDGE" in answer and "两只猫" not in answer
    assert answer_memory_intent("我的设备怎么清洗？", context) is None


@pytest.mark.parametrize(
    "text", ["我使用时无法回充", "我使用S8-AIR时有异响", "我是X9-EDGE的用户"]
)
async def test_device_complaints_do_not_overwrite_saved_profile(
    repository: PlatformRepository, text: str
) -> None:
    runtime = PlatformMemoryRuntime(repository)
    now = datetime.now(UTC)
    _, initial = await _message(repository, "我使用的型号是X9-EDGE", now - timedelta(seconds=2))
    await runtime.extract_best_effort(OWNER, initial)
    session, source = await _message(repository, text, now)
    assert await runtime.remember_statement(OWNER, source) is None
    await runtime.extract_best_effort(OWNER, source)
    ctx = await runtime.build_context(session, OWNER)
    assert [fact.content for fact in ctx.facts] == ["我使用的型号是X9-EDGE"]
    assert "X9-EDGE" in (answer_memory_intent("我的设备是什么？", ctx) or "")


async def test_device_with_fault_without_question_mark_keeps_only_the_model(
    repository: PlatformRepository,
) -> None:
    runtime = PlatformMemoryRuntime(repository)
    session, source = await _message(repository, "我的设备是S8-AIR，充不上电了", datetime.now(UTC))
    assert await runtime.remember_statement(OWNER, source) is None
    await runtime.extract_best_effort(OWNER, source)
    ctx = await runtime.build_context(session, OWNER)
    assert [fact.content for fact in ctx.facts] == ["我的设备是S8-AIR"]


@pytest.mark.parametrize(
    "text", ["我喜欢白色", "我叫小晚", "我的型号是S8-AIR", "我喜欢极简设计", "我家有两只猫"]
)
async def test_deleted_source_cannot_backfill_or_retry_but_new_message_can(
    repository: PlatformRepository, text: str
) -> None:
    before = datetime.now(UTC) - timedelta(minutes=1)
    session, original = await _message(repository, text, before)
    runtime = PlatformMemoryRuntime(repository)
    await runtime.extract_best_effort(OWNER, original)
    fact, = (await runtime.build_context(session, OWNER)).facts
    removed_at = datetime.now(UTC)
    async with repository.transaction() as tx:
        await tx.delete_memory(
            OWNER, UUID(fact.memory_id), expected_version=fact.version, now=removed_at
        )
    for _ in range(2):
        assert not (await runtime.build_context(session, OWNER)).facts
    await runtime.extract_best_effort(OWNER, original)
    assert not (await runtime.build_context(session, OWNER)).facts

    # Clock resolution varies by platform. A different message at the exact
    # deletion timestamp is ambiguous, while a later statement can confirm it.
    tied_session, tied = await _message(repository, text, removed_at)
    await runtime.extract_best_effort(OWNER, tied)
    assert not (await runtime.build_context(tied_session, OWNER)).facts
    fresh_session, fresh = await _message(repository, text, removed_at + timedelta(microseconds=1))
    await runtime.extract_best_effort(OWNER, fresh)
    fresh_fact, = (await runtime.build_context(fresh_session, OWNER)).facts
    assert fresh_fact.source_message_id == fresh.message_id
    assert fresh_fact.content == fact.content


async def test_untracked_older_variants_across_sessions_do_not_restore_a_deleted_slot(
    repository: PlatformRepository,
) -> None:
    before = datetime.now(UTC) - timedelta(minutes=2)
    stale, old = await _message(repository, "我喜欢白色", before)
    duplicate, _ = await _message(repository, "我喜欢绿色", before)
    other, _ = await _message(repository, "我喜欢绿色", before, owner="bob")
    unrelated, _ = await _message(repository, "我喜欢安静", before)
    session, removed = await _message(repository, "我喜欢绿色", before + timedelta(minutes=1))
    runtime = PlatformMemoryRuntime(repository)
    await runtime.extract_best_effort(OWNER, removed)
    fact, = (await runtime.build_context(session, OWNER)).facts
    async with repository.transaction() as tx:
        await tx.delete_memory(
            OWNER, UUID(fact.memory_id), expected_version=fact.version, now=datetime.now(UTC)
        )
    assert not (await runtime.build_context(stale, OWNER)).facts
    assert not (await runtime.build_context(duplicate, OWNER)).facts
    # Retry timestamps are execution times. The persisted source time wins.
    await runtime.extract_best_effort(
        OWNER, ConversationMessage(old.message_id, "user", old.content, datetime.now(UTC))
    )
    assert not (await runtime.build_context(stale, OWNER)).facts
    assert [f.content for f in (await runtime.build_context(other, "bob")).facts] == ["我喜欢绿色"]
    assert [f.content for f in (await runtime.build_context(unrelated, OWNER)).facts] == [
        "我喜欢安静"
    ]


async def test_replaying_pre_correction_text_keeps_the_edited_value(
    repository: PlatformRepository,
) -> None:
    before = datetime.now(UTC) - timedelta(minutes=1)
    session, original = await _message(repository, "我喜欢白色", before)
    duplicate, _ = await _message(repository, "我喜欢黑色", before)
    runtime = PlatformMemoryRuntime(repository)
    await runtime.extract_best_effort(OWNER, original)
    fact, = (await runtime.build_context(session, OWNER)).facts
    async with repository.transaction() as tx:
        await tx.update_memory(
            OWNER, UUID(fact.memory_id), content="颜色以最新说明为准", deactivate=False,
            expected_version=fact.version, now=datetime.now(UTC),
        )
    await runtime.extract_best_effort(OWNER, original)
    for sid in (session, duplicate):
        assert [f.content for f in (await runtime.build_context(sid, OWNER)).facts] == [
            "颜色以最新说明为准"
        ]


async def test_replaying_a_superseded_source_does_not_undo_a_newer_assertion(
    repository: PlatformRepository,
) -> None:
    before = datetime.now(UTC) - timedelta(minutes=1)
    old_session, old = await _message(repository, "我喜欢白色", before)
    _, new = await _message(repository, "现在我喜欢绿色", before + timedelta(seconds=1))
    runtime = PlatformMemoryRuntime(repository)
    for source in (old, new, old):
        await runtime.extract_best_effort(OWNER, source)
    assert [f.content for f in (await runtime.build_context(old_session, OWNER)).facts] == [
        "我喜欢绿色"
    ]


async def test_bounded_history_suppresses_ambiguous_replay_not_new_assertions(
    repository: PlatformRepository,
) -> None:
    before = datetime.now(UTC) - timedelta(minutes=1)
    historical, source = await _message(repository, "我喜欢白色", before)
    removed_at = before + timedelta(seconds=30)
    async with repository.transaction() as tx:
        for index in range(101):
            stale = await tx.create_memory(
                OWNER, memory_type="preference", content=f"我喜欢图案{index}", confidence=0.9,
                source_message_id=UUID(source.message_id), now=before,
            )
            await tx.delete_memory(
                OWNER, stale.id, expected_version=stale.version, now=removed_at
            )
    ambiguous, _ = await _message(repository, "我喜欢黑色", before)
    runtime = PlatformMemoryRuntime(repository)
    assert not (await runtime.build_context(historical, OWNER)).facts
    assert not (await runtime.build_context(ambiguous, OWNER)).facts
    fresh_session, fresh = await _message(
        repository, "我喜欢绿色", removed_at + timedelta(seconds=1)
    )
    await runtime.extract_best_effort(OWNER, fresh)
    assert [f.content for f in (await runtime.build_context(fresh_session, OWNER)).facts] == [
        "我喜欢绿色"
    ]


async def test_same_source_may_not_be_imported_by_another_owner_or_confirm_a_deletion(
    repository: PlatformRepository,
) -> None:
    before = datetime.now(UTC) - timedelta(minutes=1)
    session, source = await _message(repository, "我叫小晚", before)
    other, _ = await _message(repository, "你好", before, owner="bob")
    runtime = PlatformMemoryRuntime(repository)
    await runtime.extract_best_effort("bob", source)
    assert (await runtime.build_context(other, "bob")).facts == ()
    fact, = (await runtime.build_context(session, OWNER)).facts
    async with repository.transaction() as tx:
        await tx.delete_memory(
            OWNER, UUID(fact.memory_id), expected_version=fact.version, now=datetime.now(UTC)
        )
    confirmation = await runtime.remember_statement(OWNER, source)
    assert "记住了" not in (confirmation or "")
    assert not (await runtime.build_context(session, OWNER)).facts
