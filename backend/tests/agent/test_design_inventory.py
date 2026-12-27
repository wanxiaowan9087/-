from __future__ import annotations

import unittest
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

from backend.app.adapters.llm.fake import FakeReActEngine
from backend.app.adapters.llm.platform_executor import RuntimeRunExecutor
from backend.app.adapters.memory.repository import MemoryPlatformRepository
from backend.app.agent.contracts import AgentRequest, RunStatus
from backend.app.agent.runtime import (
    AgentRuntime,
    format_design_inventory,
    is_catalog_inventory_intent,
)
from backend.app.application.ports import RunExecution
from backend.app.application.streaming import RunCoordinator, encode_sse
from backend.app.mcp.robot_catalog_server import PRODUCTS, robot_catalog_recommend


class NoRetrieval:
    async def retrieve(self, query):
        raise AssertionError("display inventory needs no remote retrieval")


class DesignInventoryTests(unittest.IsolatedAsyncioTestCase):
    def test_plain_design_counts_without_sale_or_price_claim(self):
        for question in ("你们家有多少产品", "一共多少产品", "一共有多少扫地机器人", "全部型号", "产品清单"):
            answer = format_design_inventory(question)
            self.assertIsNotNone(answer, question)
            self.assertIn("共有 9 款", answer)
            self.assertIn("不代表实际库存、在售或售价", answer)
            self.assertEqual(len(answer.splitlines()), 11)
            for model in ("S8-ECHO", "X9-COMB", "M6-SPOT"):
                self.assertIn(model, answer)
            self.assertNotIn("参考价", answer)

    def test_family_scope(self):
        for family, outside in (("S8", "X9-"), ("X9", "M6-"), ("M6", "S8-")):
            for question in (f"{family}有几款", f"{family} 系列有哪些？"):
                answer = format_design_inventory(question)
                self.assertIn("共有 3 款", answer)
                self.assertNotIn(outside, answer)

    def test_history_and_availability_not_claimed(self):
        for question in ("2024年有多少产品", "截至2024-01-01有多少款机器人", "目前有多少款产品在售"):
            answer = format_design_inventory(question)
            self.assertIsNotNone(answer)
            self.assertNotIn("共有 9 款", answer)

    def test_non_inventory_does_not_override_existing_routes(self):
        for question in ("有多少产品适合我", "预算1000元有多少款机型", "X9-COMB有多少种颜色", "S8 ECHO有多少型号", "X9COMB有哪些型号", "M6-SPOT有多少型号", "梳影有多少型号", "比较X9和S8", "给我推荐一款扫地机器人"):
            self.assertIsNone(format_design_inventory(question), question)
        self.assertFalse(is_catalog_inventory_intent("X9-COMB有多少种颜色"))
        self.assertFalse(is_catalog_inventory_intent("扫地机器人有哪些功能"))

    async def test_runtime_uses_no_model_or_retrieval(self):
        engine = FakeReActEngine()
        runtime = AgentRuntime(react_engine=engine, retriever=NoRetrieval())
        for question, expected in (("你们家有多少产品", "共有 9 款"), ("X9有几款", "共有 3 款")):
            result = await runtime.execute(AgentRequest("request", "session", "user", "message", question))
            self.assertEqual(result.status, RunStatus.COMPLETED)
            self.assertEqual(result.retrieval_strategy, "catalog-design-inventory")
            self.assertIn(expected, result.public_content)
        self.assertEqual(engine.requests, [])

    async def test_actual_stream_coordinator_persists_no_recommendations(self):
        for question, expected in (("你们家有多少产品", "共有 9 款"), ("X9 系列有哪些？", "共有 3 款")):
            repository = MemoryPlatformRepository()
            now = datetime.now(UTC)
            async with repository.transaction() as tx:
                session = await tx.create_session("subject-1", "design-inventory", now)
                user, assistant, run = await tx.prepare_chat(
                    owner_id="subject-1", session_id=session.id, content=question,
                    original_user_message_id=None, session_title=None, now=now,
                )
            engine = FakeReActEngine()
            runtime = AgentRuntime(react_engine=engine, retriever=NoRetrieval())
            executor = RuntimeRunExecutor(runtime)
            coordinator = RunCoordinator(repository, executor)
            execution = RunExecution("request-1", "subject-1", session.id, run.id, user.id, assistant.id, question)
            with patch("backend.app.adapters.llm.platform_executor.recommend_robots", new_callable=AsyncMock) as recommend:
                await coordinator._execute(execution)
                recommend.assert_not_awaited()
            message = repository.messages[assistant.id]
            events = [event.event for event in repository.events[run.id]]
            self.assertIn(expected, message.content)
            self.assertEqual(message.product_recommendations, [])
            self.assertNotIn("product_recommendation", {event["event_type"] for event in events})
            self.assertEqual(events[-1]["event_type"], "done")
            self.assertNotIn(b"event: product_recommendation", b"".join(map(encode_sse, events)))
            self.assertEqual(repository.runs[run.id].retrieval_strategy, "catalog-design-inventory")
            self.assertEqual(engine.requests, [])

    async def test_legacy_mcp_scope_and_explicit_cap_unchanged(self):
        self.assertEqual(len(PRODUCTS), 6)
        result = await robot_catalog_recommend({"query": "扫地机器人", "budget_max": 2000, "limit": 6})
        self.assertEqual({x["price"] for x in result["items"]}, {1599, 1999})
        self.assertTrue(all(x["product_id"] in {p.product_id for p in PRODUCTS} for x in result["items"]))
