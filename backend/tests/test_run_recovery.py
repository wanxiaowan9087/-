from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine

from backend.app.adapters.memory.repository import MemoryPlatformRepository
from backend.app.adapters.sql.database import create_session_factory
from backend.app.adapters.sql.models import Base
from backend.app.adapters.sql.repository import SqlPlatformRepository
from backend.app.application.ports import RunExecution
from backend.app.application.run_recovery import fail_interrupted_run
from backend.app.application.streaming import RunCoordinator, event_adapter
from backend.app.domain.records import StreamEventRecord
from backend.app.repositories.ports import PlatformRepository
from backend.scripts.recover_interrupted_runs import recover


@pytest_asyncio.fixture(params=["memory", "sql"])
async def repository(request: Any, tmp_path: Path) -> AsyncIterator[PlatformRepository]:
    if request.param == "memory":
        yield MemoryPlatformRepository()
        return
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'recovery.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    adapter = SqlPlatformRepository(create_session_factory(engine), engine)
    try:
        yield adapter
    finally:
        await adapter.close()


async def arrange(repository: PlatformRepository) -> RunExecution:
    now = datetime.now(UTC)
    async with repository.transaction() as tx:
        session = await tx.create_session("alice", "recovery", now)
        user, assistant, run = await tx.prepare_chat(
            owner_id="alice",
            session_id=session.id,
            content="question",
            original_user_message_id=None,
            session_title=None,
            now=now,
        )
        await tx.add_event(
            StreamEventRecord(
                run.id,
                1,
                {
                    "event_type": "meta",
                    "sequence": 1,
                    "request_id": "test",
                    "session_id": str(session.id),
                    "run_id": str(run.id),
                    "timestamp": now.isoformat(),
                    "payload": {
                        "user_message_id": str(user.id),
                        "assistant_message_id": str(assistant.id),
                        "attempt": 1,
                        "retry_of_user_message_id": None,
                        "replayed": False,
                    },
                },
                now,
            )
        )
    return RunExecution("test", "alice", session.id, run.id, user.id, assistant.id, "question")


class BlockingExecutor:
    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self.calls = 0

    async def stream(self, execution: RunExecution) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        self.calls += 1
        self.entered.set()
        await asyncio.Event().wait()
        yield "delta", {"content": "late", "index": 0}

    async def request_cancel(self, run_id: UUID) -> None:
        pass

    async def health(self) -> str:
        return "available"

    async def close(self) -> None:
        pass


@pytest.mark.asyncio
@pytest.mark.parametrize("wait_until_started", [False, True])
async def test_shutdown_finalizes_started_and_not_yet_scheduled_runs(
    repository: PlatformRepository,
    wait_until_started: bool,
) -> None:
    execution = await arrange(repository)
    executor = BlockingExecutor()
    coordinator = RunCoordinator(repository, executor)
    await coordinator.ensure_started(execution)
    if wait_until_started:
        await asyncio.wait_for(executor.entered.wait(), 2)
    await coordinator.close()
    await coordinator.close()
    async with repository.transaction() as tx:
        run = await tx.get_run("alice", execution.run_id)
        assert run is not None and run.status == "failed"
        events = await tx.list_events(execution.run_id, 0)
        assert [item.sequence for item in events] == [1, 2]
        assert events[-1].event["event_type"] == "error"
        assert events[-1].event["payload"]["retryable"] is True
        event_adapter.validate_python(events[-1].event)
        message = await tx.get_message("alice", execution.assistant_message_id)
        assert message is not None and message.status == "failed" and message.content == ""
        assert await tx.get_run("bob", execution.run_id) is None


@pytest.mark.asyncio
async def test_offline_recovery_defaults_to_dry_run_and_is_idempotent(
    repository: PlatformRepository,
) -> None:
    execution = await arrange(repository)
    assert await recover(repository, apply=False, limit=100) == [str(execution.run_id)]
    async with repository.transaction() as tx:
        run = await tx.get_run("alice", execution.run_id)
        assert run is not None and run.status == "queued"
    assert await recover(repository, apply=True, limit=100) == [str(execution.run_id)]
    assert await recover(repository, apply=True, limit=100) == []
    async with repository.transaction() as tx:
        assert len(await tx.list_events(execution.run_id, 0)) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["completed", "cancelled", "failed", "needs_review"])
async def test_recovery_and_replay_never_restart_finished_or_review_runs(
    repository: PlatformRepository,
    status: str,
) -> None:
    execution = await arrange(repository)
    async with repository.transaction() as tx:
        await tx.update_run(
            execution.run_id, expected_statuses={"queued"}, status=status, now=datetime.now(UTC)
        )
        assert not await fail_interrupted_run(tx, execution.run_id, request_id="recovery")
    executor = BlockingExecutor()
    coordinator = RunCoordinator(repository, executor)
    await coordinator.ensure_started(execution)
    await asyncio.sleep(0.05)
    await coordinator.close()
    assert executor.calls == 0


@pytest.mark.asyncio
async def test_recovery_rolls_back_status_when_event_persistence_fails() -> None:
    repository = MemoryPlatformRepository()
    execution = await arrange(repository)
    original = repository.add_event

    async def fail(event: StreamEventRecord) -> None:
        raise RuntimeError("storage failure")

    repository.add_event = fail  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="storage failure"):
        async with repository.transaction() as tx:
            await fail_interrupted_run(tx, execution.run_id, request_id="recovery")
    repository.add_event = original  # type: ignore[method-assign]
    assert repository.runs[execution.run_id].status == "queued"
    assert len(repository.events[execution.run_id]) == 1
