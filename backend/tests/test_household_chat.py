"""Offline regression through FastAPI, SSE, the local catalog, memory and usage reporting."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock
from uuid import uuid4

from httpx import ASGITransport, AsyncClient

from backend.app.adapters.llm.fake import FakeReActEngine
from backend.app.adapters.llm.memory_selector import GroundedMemorySelector
from backend.app.adapters.llm.platform_executor import RuntimeRunExecutor
from backend.app.adapters.memory.platform_runtime import PlatformMemoryRuntime
from backend.app.adapters.memory.repository import MemoryPlatformRepository
from backend.app.agent.runtime import AgentRuntime
from backend.app.core.config import Settings
from backend.app.main import create_app
from backend.app.rag.models import RetrievalResult


async def test_household_sse_respects_budget_and_memory_scope_without_model_calls(tmp_path):
    repo = MemoryPlatformRepository()
    generator = FakeReActEngine()
    retriever = AsyncMock()
    retriever.retrieve.return_value = RetrievalResult(hits=(), confidence=0)
    selector = AsyncMock()
    runtime = AgentRuntime(
        react_engine=generator,
        retriever=retriever,
        memory=PlatformMemoryRuntime(repo),
        memory_fallback=GroundedMemorySelector(selector),
    )
    app = create_app(
        Settings(
            _env_file=None,
            environment="test",
            database_url="sqlite+aiosqlite://",
            redis_url=None,
            uploads_dir=str(tmp_path),
            demo_auth_enabled=True,
        ),
        repository=repo,
        executor=RuntimeRunExecutor(runtime),
    )

    def headers():
        return {"Authorization": "Bearer alice:user", "Idempotency-Key": str(uuid4())}

    async def new_session(client):
        response = await client.post("/api/v1/sessions", json={}, headers=headers())
        assert response.status_code == 201
        return response.json()["data"]["id"]

    async def send(client, session, text):
        response = await client.post(
            "/api/v1/chat/stream",
            json={"mode": "new", "session_id": session, "content": text},
            headers=headers(),
        )
        assert response.status_code == 200
        events = [
            json.loads(line[5:]) for line in response.text.splitlines() if line.startswith("data:")
        ]
        assert events[-1]["event_type"] == "done"
        assert events[-1]["payload"]["outcome"] == "completed"
        answer = "".join(e["payload"]["content"] for e in events if e["event_type"] == "delta")
        cards = [e["payload"] for e in events if e["event_type"] == "product_recommendation"]
        return answer, cards

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            session = await new_session(client)
            answer, cards = await send(
                client, session, "我家不大，养了两只猫，预算三千左右，哪款合适？"
            )
            assert "两只猫" in answer and "S8-AIR" in answer
            assert any(card["model"] == "S8-AIR" for card in cards)
            assert all(card["model"] in answer and card["price"] <= 3000 for card in cards)

            answer, cards = await send(client, session, "那预算改成1500元以内呢？")
            assert "没有" in answer and "1500" in answer and not cards
            answer, cards = await send(client, session, "我的预算上限是多少？")
            assert "不超过 1500 元" in answer and not cards

            second = await new_session(client)
            for current in (session, second):
                answer, cards = await send(client, current, "我家有养什么动物吗")
                assert "两只猫" in answer and "预算" not in answer and not cards
            answer, cards = await send(client, second, "我的预算上限是多少？")
            assert "1500" not in answer and "3000" not in answer and not cards

            usage = await client.get(
                "/api/v1/admin/model-usage", headers={"Authorization": "Bearer analyst:admin"}
            )
            assert usage.status_code == 200 and usage.json()["data"]["calls"] == 0
            selector.ainvoke.assert_not_awaited()
            retriever.retrieve.assert_not_awaited()
            assert not generator.requests
    finally:
        await app.state.platform_service.close()
