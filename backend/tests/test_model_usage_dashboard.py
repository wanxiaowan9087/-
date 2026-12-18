from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.app.adapters.sql.models import ModelTokenUsageModel
from backend.app.adapters.sql.repository import SqlPlatformRepository
from backend.app.core.model_usage import (
    ModelUsage,
    ModelUsageScope,
    current_model_usage,
    metered_invoke,
)

ADMIN = {"Authorization": "Bearer analyst:admin"}


@pytest.mark.asyncio
async def test_admin_dashboard_filters_and_preserves_unknowns(scenario_harness):
    client = scenario_harness.client
    now = datetime.now(UTC)
    rows = (
        ModelUsage(uuid4(), "qwen-plus", "answer", now - timedelta(hours=1), 120, 30, 150),
        ModelUsage(uuid4(), "qwen-plus", "answer", now - timedelta(hours=2)),
        ModelUsage(uuid4(), "qwen-turbo", "intent", now - timedelta(hours=3), 0, 0, 0),
        ModelUsage(uuid4(), None, "intent", now - timedelta(hours=4), 8, None, None),
        ModelUsage(uuid4(), "older", "answer", now - timedelta(days=15), 3, 2, 5),
    )
    async with scenario_harness.repository.transaction() as tx:
        await tx.record_model_usage(rows)
    url = "/api/v1/admin/model-usage"
    assert (await client.get(url)).status_code == 401
    for role in ("user", "reviewer"):
        assert (
            await client.get(url, headers={"Authorization": f"Bearer test:{role}"})
        ).status_code == 403
    result = await client.get(url, headers=ADMIN)
    assert result.status_code == 200
    assert result.headers["Cache-Control"] == "private, no-store"
    data = result.json()["data"]
    assert (data["calls"], data["incomplete_calls"]) == (4, 2)
    assert (data["input_tokens"], data["output_tokens"], data["total_tokens"]) == (128, 30, 150)
    assert data["models"] == [
        {
            "model": "qwen-plus",
            "calls": 2,
            "incomplete_calls": 1,
            "input_tokens": 120,
            "output_tokens": 30,
            "total_tokens": 150,
        },
        {
            "model": "qwen-turbo",
            "calls": 1,
            "incomplete_calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
        },
        {
            "model": None,
            "calls": 1,
            "incomplete_calls": 1,
            "input_tokens": 8,
            "output_tokens": None,
            "total_tokens": None,
        },
    ]
    earlier = await client.get(url, params={"days": 30}, headers=ADMIN)
    assert earlier.json()["data"]["total_tokens"] == 155
    assert (await client.get(url, params={"days": 91}, headers=ADMIN)).status_code == 422


@pytest.mark.asyncio
async def test_empty_dashboard_uses_null_not_fake_zero(client):
    data = (await client.get("/api/v1/admin/model-usage", headers=ADMIN)).json()["data"]
    assert data["models"] == []
    assert data["calls"] == 0
    assert data["total_tokens"] is None


@pytest.mark.asyncio
async def test_sql_grouped_aggregates_keep_actual_zero_and_partial_values():
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(ModelTokenUsageModel.__table__.create)
        repo = SqlPlatformRepository(async_sessionmaker(engine, expire_on_commit=False), engine)
        now = datetime.now(UTC)
        async with repo.transaction() as tx:
            await tx.record_model_usage(
                (
                    ModelUsage(uuid4(), "qwen", "answer", now, 0, 0, 0),
                    ModelUsage(uuid4(), "qwen", "intent", now, 6, None, None),
                    ModelUsage(uuid4(), "older", "answer", now - timedelta(days=8), 10, 10, 20),
                )
            )
        async with repo.transaction() as tx:
            rows = await tx.summarize_model_usage(
                since=now - timedelta(days=7), until=now + timedelta(seconds=1)
            )
        assert len(rows) == 1
        assert rows[0].model_dump() == {
            "model": "qwen",
            "calls": 2,
            "incomplete_calls": 1,
            "input_tokens": 6,
            "output_tokens": 0,
            "total_tokens": 0,
        }
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_direct_metering_tracks_only_numeric_metadata_and_failures():
    class Demo:
        model_name = "qwen-configured"

        async def ainvoke(self, prompt):
            if prompt == "error":
                raise TimeoutError
            return SimpleNamespace(
                content="never store this content",
                response_metadata={
                    "model_name": "qwen-actual",
                    "token_usage": {
                        "input_tokens": 5,
                        "output_tokens": 0,
                    },
                },
            )

    scope = ModelUsageScope()
    token = current_model_usage.set(scope)
    try:
        result = await metered_invoke(Demo(), "question not retained", "intent")
        assert result.content
        with pytest.raises(TimeoutError):
            await metered_invoke(Demo(), "error", "intent")
    finally:
        current_model_usage.reset(token)
    first, second = scope.calls.values()
    assert (first.model, first.input_tokens, first.output_tokens, first.total_tokens) == (
        "qwen-actual",
        5,
        0,
        5,
    )
    assert (second.model, second.total_tokens) == ("qwen-configured", None)
    assert "never store" not in repr(scope.calls)
    assert "question not retained" not in repr(scope.calls)


@pytest.mark.asyncio
async def test_langchain_callback_captures_actual_model_result_without_text():
    pytest.importorskip("langchain_core")
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage

    from backend.app.adapters.llm.model_usage_callback import ModelUsageCallback

    scope = ModelUsageScope()
    fake = FakeMessagesListChatModel(
        responses=[
            AIMessage(
                content="private answer",
                response_metadata={"model_name": "qwen-reported"},
                usage_metadata={"input_tokens": 7, "output_tokens": 3, "total_tokens": 10},
            ),
        ]
    )
    await fake.ainvoke(
        "private prompt", config={"callbacks": [ModelUsageCallback(scope, "qwen-fallback")]}
    )
    (row,) = scope.calls.values()
    assert (row.model, row.stage, row.total_tokens) == ("qwen-reported", "answer", 10)
    assert "private" not in repr(row)


@pytest.mark.asyncio
async def test_chat_run_persists_one_observation_and_replay_does_not_count_again():
    import asyncio

    from httpx import ASGITransport, AsyncClient

    from backend.app.adapters.memory.repository import MemoryPlatformRepository
    from backend.app.core.config import Settings
    from backend.app.main import create_app
    from backend.tests.conftest import FakeExecutor

    class MeasuredExecutor(FakeExecutor):
        async def stream(self, execution):
            scope = current_model_usage.get()
            assert scope is not None
            key = scope.start("qwen-test", "answer")
            scope.finish(
                key,
                SimpleNamespace(
                    usage_metadata={
                        "input_tokens": 10,
                        "output_tokens": 2,
                        "total_tokens": 12,
                    }
                ),
            )
            async for event in super().stream(execution):
                yield event

    app = create_app(
        Settings(
            environment="test",
            database_url="sqlite+aiosqlite://",
            redis_url=None,
            demo_auth_enabled=True,
        ),
        repository=MemoryPlatformRepository(),
        executor=MeasuredExecutor(),
    )
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            user = {"Authorization": "Bearer alice:user"}
            session = await client.post(
                "/api/v1/sessions",
                json={},
                headers={**user, "Idempotency-Key": "metering-session-01"},
            )
            body = {"mode": "new", "session_id": session.json()["data"]["id"], "content": "hello"}
            headers = {**user, "Idempotency-Key": "metering-stream-01"}
            first = await client.post("/api/v1/chat/stream", json=body, headers=headers)
            assert first.status_code == 200
            replay = await client.post(
                "/api/v1/chat/stream",
                json=body,
                headers={**headers, "Last-Event-ID": "1"},
            )
            assert replay.headers["Idempotency-Replayed"] == "true"
            for _ in range(30):
                data = (await client.get("/api/v1/admin/model-usage", headers=ADMIN)).json()["data"]
                if data["calls"]:
                    break
                await asyncio.sleep(0.01)
            assert data["calls"] == 1
            assert data["models"][0]["model"] == "qwen-test"
            assert data["total_tokens"] == 12
    finally:
        await app.state.platform_service.close()


def test_sqlite_migration_creates_and_drops_only_usage_table(monkeypatch):
    import importlib

    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    migration = importlib.import_module(
        "backend.migrations.versions.20261213_0011_model_token_usage"
    )
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
        migration.upgrade()
        columns = {
            column["name"] for column in sa.inspect(connection).get_columns("model_token_usage")
        }
        assert columns == {
            "id",
            "model",
            "stage",
            "occurred_at",
            "input_tokens",
            "output_tokens",
            "total_tokens",
        }
        assert len(sa.inspect(connection).get_indexes("model_token_usage")) == 1
        migration.downgrade()
        assert sa.inspect(connection).get_table_names() == []
    engine.dispose()


@pytest.mark.asyncio
async def test_react_stream_counts_usage_only_final_chunk():
    pytest.importorskip("langchain")
    from langchain_core.language_models.chat_models import BaseChatModel
    from langchain_core.messages import AIMessageChunk
    from langchain_core.outputs import ChatGenerationChunk

    from backend.app.adapters.llm.langchain_react import LangChainReActEngine
    from backend.app.agent.contracts import AgentModelRequest, ConversationMode
    from backend.app.agent.tooling import ToolExecutor, ToolRegistry

    class StreamingFixture(BaseChatModel):
        @property
        def _llm_type(self):
            return "usage-fixture"

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            raise AssertionError("fixture must stream")

        def _stream(self, messages, stop=None, run_manager=None, **kwargs):
            yield ChatGenerationChunk(message=AIMessageChunk(content="A test answer."))
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    response_metadata={"model_name": "qwen-streamed"},
                    usage_metadata={"input_tokens": 28, "output_tokens": 5, "total_tokens": 33},
                )
            )

    engine = LangChainReActEngine(
        model=StreamingFixture(),
        tool_executor=ToolExecutor(ToolRegistry()),
        chat_system_prompt="test",
        report_system_prompt="test",
        model_name="qwen-configured",
    )
    scope = ModelUsageScope()
    token = current_model_usage.set(scope)
    try:
        draft = await engine.generate(
            AgentModelRequest(
                run_id="test",
                mode=ConversationMode.CHAT,
                user_text="help",
                rendered_context="",
                short_term_messages=(),
                conversation_summary=None,
                long_term_facts=(),
                report_scope=None,
            )
        )
    finally:
        current_model_usage.reset(token)
    assert draft.content == "A test answer."
    (row,) = scope.calls.values()
    assert (row.model, row.input_tokens, row.output_tokens, row.total_tokens) == (
        "qwen-streamed",
        28,
        5,
        33,
    )
